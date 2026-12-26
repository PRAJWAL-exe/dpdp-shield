import unicodedata
import unittest

from dpdp_shield import Entity, ShieldedModel, TextMessage, redact_text
from dpdp_shield.checksum import aadhaar_checksum


# Every row uses local labels, an invalid-checksum Aadhaar-shaped fixture, a
# malformed PAN, an unfamiliar UPI handle and a masked phone number. None relies
# solely on the language-independent structural rules.
REGIONAL_FIXTURES = (
    (
        "Hindi", "आधार संख्या", "पैन नंबर", "यूपीआई आईडी", "फ़ोन नंबर", "०१२३ ४५६७ ८९०१", "१२३४", "९XXX १२३४५",
        "ऑर्डर नंबर: 9000000000, रकम ₹४९९",
    ),
    (
        "Kannada", "ಆಧಾರ್ ಸಂಖ್ಯೆ", "ಪ್ಯಾನ್ ನಂಬರ್", "ಯುಪಿಐ ಐಡಿ", "ಮೊಬೈಲ್ ಸಂಖ್ಯೆ", "೦೧೨೩ ೪೫೬೭ ೮೯೦೧", "೧೨೩೪", "೯XXX ೧೨೩೪೫",
        "ಆರ್ಡರ್ ಸಂಖ್ಯೆ: 9000000000, ಮೊತ್ತ ₹೪೯೯",
    ),
    (
        "Tamil", "ஆதார் எண்", "பான் எண்", "யுபிஐ ஐடி", "தொலைபேசி எண்", "௦௧௨௩ ௪௫௬௭ ௮௯௦௧", "௧௨௩௪", "௯XXX ௧௨௩௪௫",
        "ஆர்டர் எண்: 9000000000, தொகை ₹௪௯௯",
    ),
    (
        "Telugu", "ఆధార్ సంఖ్య", "పాన్ నంబర్", "యూపీఐ ఐడీ", "ఫోన్ నంబరు", "౦౧౨౩ ౪౫౬౭ ౮౯౦౧", "౧౨౩౪", "౯XXX ౧౨౩౪౫",
        "ఆర్డర్ సంఖ్య: 9000000000, మొత్తం ₹౪౯౯",
    ),
)


class RegionalTests(unittest.TestCase):
    def test_native_labels_and_number_shapes_reach_provider_redacted(self) -> None:
        model = ShieldedModel(lambda request: request.messages[0].content)
        expected_counts = {Entity.AADHAAR: 1, Entity.PAN: 1, Entity.UPI_ID: 1, Entity.PHONE: 1}
        for language, aadhaar, pan, upi, phone, uid_digits, pan_digits, phone_digits, tail in REGIONAL_FIXTURES:
            with self.subTest(language=language):
                first_chunk = f"{aadhaar}：{uid_digits[:7]}"
                second_chunk = (
                    f"{uid_digits[7:]} | {pan}: AAAAZ-{pan_digits}-A | "
                    f"{upi}: shield.fixture [at] newhandle | {phone}: {phone_digits} | {tail}"
                )
                expected = (
                    f"{aadhaar}：[AADHAAR] | {pan}: [PAN] | "
                    f"{upi}: [UPI_ID] | {phone}: [PHONE] | {tail}"
                )
                source = first_chunk + second_chunk
                filtered = redact_text(source)
                self.assertEqual(filtered.text, expected)
                self.assertEqual(filtered.counts, expected_counts)
                self.assertEqual(source[filtered.spans[0].start:filtered.spans[0].end], uid_digits)
                self.assertEqual(redact_text(filtered.text).text, expected)
                self.assertEqual(model.send([TextMessage("user", (first_chunk, second_chunk))]), expected)

    def test_spelled_digits_in_each_language(self) -> None:
        fixtures = (
            ("फ़ोन नंबर", "नौ आठ सात छह पाँच चार तीन दो एक शून्य"),
            ("ಫೋನ್ ಸಂಖ್ಯೆ", "ಒಂಬತ್ತು ಎಂಟು ಏಳು ಆರು ಐದು ನಾಲ್ಕು ಮೂರು ಎರಡು ಒಂದು ಸೊನ್ನೆ"),
            ("மொபைல் எண்", "ஒன்பது எட்டு ஏழு ஆறு ஐந்து நான்கு மூன்று இரண்டு ஒன்று சுழியம்"),
            ("మొబైల్ నంబర్", "తొమ్మిది ఎనిమిది ఏడు ఆరు ఐదు నాలుగు మూడు రెండు ఒకటి సున్నా"),
        )
        aadhaar_labels = (fixture[1] for fixture in REGIONAL_FIXTURES)
        for (cue, digits), aadhaar in zip(fixtures, aadhaar_labels, strict=True):
            with self.subTest(cue=cue):
                source = unicodedata.normalize("NFD", f"{cue}: {digits}.")
                self.assertEqual(redact_text(source).text, f"{unicodedata.normalize('NFD', cue)}: [PHONE].")
                source = f"{aadhaar}: 00 {digits}."
                self.assertEqual(redact_text(source).text, f"{aadhaar}: [AADHAAR].")

    def test_mixed_scripts_and_attached_suffixes(self) -> None:
        fixtures = (
            ("ಆಧಾರ್ ಸಂಖ್ಯೆ೦೧೨೩ ೪೫೬೭ ೮೯೦೧", "ಆಧಾರ್ ಸಂಖ್ಯೆ[AADHAAR]"),
            ("मेरा आधार क्रम: ०१२३ ४५O७ ८९०१", "मेरा आधार क्रम: [AADHAAR]"),
            ("UPIஐடி: shield.fixture@newhandle", "UPIஐடி: [UPI_ID]"),
            ("யுபிஐ IDக்கு shield.fixture@newhandle", "யுபிஐ IDக்கு [UPI_ID]"),
            ("మొబైల్: 9XXX ౧౨3௪५", "మొబైల్: [PHONE]"),
            ("PANカードABCPZ1234Dです", "PANカード[PAN]です"),
            ("இது shield.fixture@upiக்கு", "இது [UPI_ID]க்கு"),
            ("என் போன் எண்: ௯XXX ௧௨௩௪௫", "என் போன் எண்: [PHONE]"),
        )
        for source, expected in fixtures:
            with self.subTest(source=source):
                self.assertEqual(redact_text(source).text, expected)

    def test_all_decimal_digit_sets_work_without_regional_labels(self) -> None:
        # Select the zero of every decimal set available in this Python runtime.
        zeros = [value for value in range(0x110000) if unicodedata.decimal(chr(value), -1) == 0]
        base = "29847601023"
        checksum_fixture = next(base + digit for digit in "0123456789" if aadhaar_checksum(base + digit))
        for zero in zeros:
            with self.subTest(script=unicodedata.name(chr(zero))):
                digits = str.maketrans("0123456789", "".join(chr(zero + i) for i in range(10)))
                phone = "+1 (202) 555-0100".translate(digits)
                pan = "ABCPZ1234D".translate(digits)
                aadhaar = checksum_fixture.translate(digits)
                upi = "0123456789@upi".translate(digits)
                source = f"連絡先{phone}です。資料{pan}です。本人{aadhaar}です。支払{upi}です。"
                expected = "連絡先[PHONE]です。資料[PAN]です。本人[AADHAAR]です。支払[UPI_ID]です。"
                self.assertEqual(redact_text(source).text, expected)

    def test_payment_cues_keep_nearby_email_and_references(self) -> None:
        for cue in ("पैसे भेजो", "ಹಣ ಕಳುಹಿಸಿ", "பணம் அனுப்புங்கள்", "డబ్బు పంపండి"):
            with self.subTest(cue=cue):
                source = f"{cue}: shield.fixture@newhandle; mail@example.test; mail@upi.भारत; REF-2048."
                expected = f"{cue}: [UPI_ID]; mail@example.test; mail@upi.भारत; REF-2048."
                self.assertEqual(redact_text(source).text, expected)
