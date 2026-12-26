"""Native-script cues for context-sensitive recognition."""

import re
from collections.abc import Iterable

from .normalize import matching_view


# The structural detectors also work without these cues. These terms help with
# masked values, spelled-out digits, typos and unfamiliar payment handles.
REGIONAL_LABELS = {
    "AADHAAR": (
        "आधार", "आधार कार्ड", "ಆಧಾರ್", "ಆಧಾರ್ ಕಾರ್ಡ್", "ಆಧಾರ", "ಆಧಾರ ಕಾರ್ಡ್",
        "ஆதார்", "ஆதார் அட்டை", "ஆதார் கார்டு", "ఆధార్", "ఆధార్ కార్డు", "ఆధార్ కార్డ్",
    ),
    "PAN": (
        "पैन", "पान", "पैन कार्ड", "पान कार्ड", "ಪ್ಯಾನ್", "ಪ್ಯಾನ್ ಕಾರ್ಡ್", "ಪಾನ್", "ಪಾನ್ ಕಾರ್ಡ್",
        "பான்", "பான் அட்டை", "பான் கார்டு", "பேன்", "పాన్", "పాన్ కార్డు", "పాన్ కార్డ్", "ప్యాన్",
    ),
    "UPI_ID": (
        "यूपीआई", "यूपी आई", "यूपीआइ", "UPIआईडी", "ಭೀಮ್ ಯುಪಿಐ", "ಯುಪಿಐ", "ಯೂಪಿಐ", "ಯು ಪಿ ಐ", "UPIಐಡಿ",
        "ಪಾವತಿ ವಿಳಾಸ", "யுபிஐ", "யூபிஐ", "யு பி ஐ", "யு.பி.ஐ", "UPIஐடி", "கட்டண முகவரி",
        "యూపీఐ", "యుపీఐ", "యూపిఐ", "యుపిఐ", "యూ పీ ఐ", "UPIఐడీ", "చెల్లింపు చిరునామా",
    ),
    "PHONE": (
        "मोबाइल", "फोन", "फ़ोन", "व्हाट्सऐप", "व्हाट्सएप", "वॉट्सऐप", "कॉल", "नंबर", "नम्बर",
        "ಮೊಬೈಲ್", "ಫೋನ್", "ದೂರವಾಣಿ", "ಸಂಪರ್ಕ ಸಂಖ್ಯೆ", "ವಾಟ್ಸಾಪ್", "ವಾಟ್ಸಪ್", "ವಾಟ್ಸ್ಆಪ್",
        "மொபைல்", "போன்", "ஃபோன்", "தொலைபேசி", "கைபேசி", "அலைபேசி", "வாட்ஸ்அப்", "வாட்ஸ்ஆப்",
        "మొబైల్", "ఫోన్", "చరవాణి", "దూరవాణి", "వాట్సాప్", "వాట్సప్", "వాట్స్ఆప్",
    ),
}

QUALIFIERS = (
    "नंबर", "नम्बर", "संख्या", "क्रम", "आईडी", "आई डी", "कार्ड", "है", "का", "के", "पर", "पे", "अंक",
    "ಸಂಖ್ಯೆ", "ಸಂಖ್ಯೆಯ", "ನಂಬರ್", "ನಂಬರ", "ಐಡಿ", "ಐಡಿಗೆ", "ಐಡಿಯ", "ಕಾರ್ಡ್", "ಇದು", "ಗೆ", "ಅಂಕೆಗಳು",
    "எண்", "எண்ணின்", "நம்பர்", "ஐடி", "ஐடியை", "அட்டை", "கார்டு", "இது", "இதுதான்", "இலக்கங்கள்",
    "సంఖ్య", "సంఖ్యలో", "నంబర్", "నంబరు", "నం", "ఐడి", "ఐడీ", "ఐడీకి", "కార్డు", "ఇది", "అంకెలు", "కి",
    "IDಗೆ", "IDக்கு", "IDకి",
)
PARTIAL_TERMS = (
    "आखिरी चार", "अंतिम चार", "ಕೊನೆಯ ನಾಲ್ಕು", "கடைசி நான்கு", "చివరి నాలుగు",
)
PAYMENT_TERMS = (
    "भुगतान", "पैसे", "पैसे भेजो", "ಹಣ ಕಳುಹಿಸಿ", "ಪಾವತಿಸಿ", "பணம் அனுப்பு", "பணம் அனுப்புங்கள்",
    "பணம் செலுத்துங்கள்", "డబ్బు పంపండి", "చెల్లించండి",
)
REFERENCE_TERMS = (
    "ऑर्डर", "राशि", "कीमत", "चालान", "ಆರ್ಡರ್", "ಆದೇಶ", "ಮೊತ್ತ", "ಬೆಲೆ", "ಇನ್‌ವಾಯ್ಸ್",
    "ஆர்டர்", "தொகை", "விலை", "விலைப்பட்டியல்", "ఆర్డర్", "మొత్తం", "ధర", "ఇన్వాయిస్",
)

# Each row is ordered from zero to nine. Spelling variants share a field.
DIGIT_ROWS = (
    "zero|oh one two three four five six seven eight nine",
    "शून्य|जीरो|ज़ीरो एक दो तीन चार पांच|पाँच छह|छः|छे सात आठ नौ",
    "shunya|sunya|sifar ek do teen char|chaar paanch|panch chhe|chhah|che saat aath nau|nava",
    "ಸೊನ್ನೆ|ಶೂನ್ಯ|ಜೀರೋ ಒಂದು ಎರಡು ಮೂರು ನಾಲ್ಕು ಐದು ಆರು ಏಳು ಎಂಟು ಒಂಬತ್ತು|ಒಂಭತ್ತು",
    "பூஜ்ஜியம்|பூச்சியம்|சுழியம்|சைபர்|ஜீரோ ஒன்று|ஒரு இரண்டு|இரு மூன்று நான்கு|நாலு ஐந்து ஆறு ஏழு எட்டு ஒன்பது",
    "సున్నా|సున్న|శూన్యం|జీరో ఒకటి|ఒక రెండు మూడు నాలుగు ఐదు ఆరు ఏడు ఎనిమిది తొమ్మిది",
)
DIGIT_WORDS = {
    matching_view(spelling).text: str(value)
    for row in DIGIT_ROWS
    for value, variants in enumerate(row.split())
    for spelling in variants.split("|")
}


def literal_terms(terms: Iterable[str]) -> str:
    """Build an alternation from data, with longer aliases tried first."""
    normalized = {matching_view(term).text for term in terms}
    ordered = sorted(normalized, key=lambda term: (-len(term), term))
    return "(?:" + "|".join(re.escape(term).replace(r"\ ", r"[ -]{1,3}") for term in ordered) + ")"
