import unittest
from itertools import product
from unittest.mock import patch

import phonenumbers

from dpdp_shield import DEFAULT_POLICY, Entity, Policy, ShieldError, redact_text
from dpdp_shield.checksum import aadhaar_checksum


def indian_number(number_type: int, *, international: bool = False) -> str:
    fixture = phonenumbers.example_number_for_type("IN", number_type)
    output_format = (
        phonenumbers.PhoneNumberFormat.INTERNATIONAL
        if international else phonenumbers.PhoneNumberFormat.NATIONAL
    )
    return phonenumbers.format_number(fixture, output_format)


class FilterTests(unittest.TestCase):
    def assert_redacts(self, source: str, expected: str) -> None:
        result = redact_text(source)
        self.assertEqual(result.text, expected)
        self.assertEqual(redact_text(result.text).text, expected)

        # The reported original spans must reproduce exactly what was replaced.
        cursor = 0
        rebuilt = []
        for span in result.spans:
            self.assertLess(span.start, span.end)
            self.assertGreaterEqual(span.start, cursor)
            rebuilt.extend((source[cursor:span.start], f"[{span.entity}]"))
            cursor = span.end
        rebuilt.append(source[cursor:])
        self.assertEqual("".join(rebuilt), expected)

    def test_mixed_hinglish(self) -> None:
        source = (
            "Aadhaar XXXX XXXX १२३४, PAN AAAAA0000A, UPI shield.test [at] testvpa, "
            "WhatsApp +91 9XXXX 12345. Order REF-2048, total ₹499."
        )
        self.assert_redacts(
            source, "Aadhaar [AADHAAR], PAN [PAN], UPI [UPI_ID], "
            "WhatsApp [PHONE]. Order REF-2048, total ₹499.",
        )
        self.assertEqual(redact_text(source).counts, {
            Entity.AADHAAR: 1, Entity.PAN: 1, Entity.UPI_ID: 1, Entity.PHONE: 1,
        })

    def test_aadhaar_with_or_without_format_evidence(self) -> None:
        self.assertTrue(aadhaar_checksum("2363"))
        self.assertFalse(aadhaar_checksum("2364"))
        base = "29847601023"
        checksum_fixture = next(base + str(digit) for digit in range(10) if aadhaar_checksum(base + str(digit)))
        cases = (
            (f"Ref in transcript ({checksum_fixture}).", "Ref in transcript ([AADHAAR])."),
            ("Aadhar no is 0123\u00a0४५६७—８９０१", "Aadhar no is [AADHAAR]"),
            ("आधार कार्ड - ०१२३\r\n४५६७\r\n८९०१", "आधार कार्ड - [AADHAAR]"),
            ("Aadhaar 0123 45O7 8901", "Aadhaar [AADHAAR]"),
            ("Aadhaar last four: १२३४", "Aadhaar last four: [AADHAAR]"),
            ("masked XXXX-XXXX-१२३४", "masked [AADHAAR]"),
            (f"UTR: {checksum_fixture}", f"UTR: {checksum_fixture}"),
            (f"value: 2{checksum_fixture}5", f"value: 2{checksum_fixture}5"),
        )
        for source, expected in cases:
            with self.subTest(source=source):
                self.assert_redacts(source, expected)

    def test_incomplete_aadhaar_in_kannada_english_text(self) -> None:
        for source, expected in (
            ("nanna aadhaar 2012345678 but check my order", "nanna aadhaar [AADHAAR] but check my order"),
            ("nanna aadhara sankhye: 20123456789", "nanna aadhara sankhye: [AADHAAR]"),
            ("ನನ್ನ ಆಧಾರ್ ಸಂಖ್ಯೆ ೨೦೧೨-೩೪೫-೬೭೮", "ನನ್ನ ಆಧಾರ್ ಸಂಖ್ಯೆ [AADHAAR]"),
            ("nanna aadhaar 9012345678", "nanna aadhaar [AADHAAR]"),
            ("Order number: 2012345678", "Order number: 2012345678"),
        ):
            with self.subTest(source=source):
                self.assert_redacts(source, expected)

    def test_pan_rules(self) -> None:
        for source, expected in (
            ("Form: abcpz1234d.", "Form: [PAN]."),
            ("पैन नंबर: ＡＡＡＡＡ‐００００‐Ａ", "पैन नंबर: [PAN]"),
            ("PAN: A B C P Z X X X X D", "PAN: [PAN]"),
            ("PAN कार्ड: AAAAA0000A", "PAN कार्ड: [PAN]"),
            ("SKU ABCPZ1234D and prefix_XABCPZ1234D3", "SKU ABCPZ1234D and prefix_XABCPZ1234D3"),
        ):
            with self.subTest(source=source):
                self.assert_redacts(source, expected)

    def test_upi_rules_and_overlap(self) -> None:
        mobile = indian_number(phonenumbers.PhoneNumberType.MOBILE)
        digits = "".join(char for char in mobile if char.isdigit())[-10:]
        for source, expected in (
            ("Send to (phase1.fixture＠ＯＫＡＸＩＳ).", "Send to ([UPI_ID])."),
            ("VPA: phase1.fixture (at) newlyregistered", "VPA: [UPI_ID]"),
            ("यूपीआई आईडी है phase1.fixture @ newhandle", "यूपीआई आईडी है [UPI_ID]"),
            ("phase1.fixture%40sbi and phase1.fixture @ axl", "[UPI_ID] and [UPI_ID]"),
            (f"Pay {digits}@ybl.", "Pay [UPI_ID]."),
            ("phase1.fixture@okaxis.example", "phase1.fixture@okaxis.example"),
            ("Email: sample@example.test", "Email: sample@example.test"),
            ("Use [pay](upi://pay?pa=phase1%40newhandle&pn=Fixture)", "Use [pay]([UPI_ID])"),
            ("Link upi%3A%2F%2Fpay%3Fpa%3Dphase1%40newhandle.", "Link [UPI_ID]."),
        ):
            with self.subTest(source=source):
                self.assert_redacts(source, expected)

    def test_phone_formats(self) -> None:
        national = indian_number(phonenumbers.PhoneNumberType.MOBILE)
        international = indian_number(phonenumbers.PhoneNumberType.MOBILE, international=True)
        fixed = indian_number(phonenumbers.PhoneNumberType.FIXED_LINE)
        for source, expected in (
            (f"Number ({national}).", "Number ([PHONE])."),
            (f"Call {international} ext. 123.", "Call [PHONE]."),
            (f"Tel. {fixed} ext 12", "Tel. [PHONE]"),
            (f"Send to {international.replace('+', '00')} okay?", "Send to [PHONE] okay?"),
            ("Our test line is +1 (202) 555-0100.", "Our test line is [PHONE]."),
            ("tel:+12025550100;ext=123", "tel:[PHONE]"),
            ("phone: nine आठ seven छह five चार three दो one शून्य.", "phone: [PHONE]."),
            ("फोन नंबर 9xx-xx1-2345", "फोन नंबर [PHONE]"),
            ("mobile ending in 1234", "mobile ending in [PHONE]"),
            (f"Order number {national}", f"Order number {national}"),
            (f"{international} ₹499", "[PHONE] ₹499"),
        ):
            with self.subTest(source=source):
                self.assert_redacts(source, expected)

    def test_original_unicode_spans_and_adjacent_matches(self) -> None:
        source = "🙂 ﬃ e\u0301 [आधार ०१\u200d२३-४५६७-८९०१], pan ＡＡＡＡＡ００００Ａ."
        self.assert_redacts(source, "🙂 ﬃ e\u0301 [आधार [AADHAAR]], pan [PAN].")
        first_match = redact_text(source).spans[0]
        self.assertEqual(source[first_match.start:first_match.end], "०१\u200d२३-४५६७-८९०१")
        self.assert_redacts("ABCpZ1234D;fixture@upi", "[PAN];[UPI_ID]")
        self.assert_redacts("[AADHAAR] [PAN] [UPI_ID] [PHONE] [REDACTED]", "[AADHAAR] [PAN] [UPI_ID] [PHONE] [REDACTED]")

    def test_mobile_grouping_and_prefix_combinations(self) -> None:
        number = phonenumbers.example_number_for_type("IN", phonenumbers.PhoneNumberType.MOBILE)
        digits = phonenumbers.national_significant_number(number)
        combinations = product(((5,), (3, 6), (4, 7), (2, 6)), ("", "+91", "0091", "0"),
                               (" ", "-", "\u202f", "\u200b"))
        for cuts, prefix, separator in combinations:
            chunks = [digits[start:end] for start, end in zip((0, *cuts), (*cuts, len(digits)))]
            value = separator.join(([prefix] if prefix else []) + chunks)
            with self.subTest(cuts=cuts, prefix=prefix, separator=separator):
                self.assert_redacts(value, "[PHONE]")

    def test_conflicting_entity_labels_leave_no_numeric_fragments(self) -> None:
        international = indian_number(phonenumbers.PhoneNumberType.MOBILE, international=True)
        self.assert_redacts(f"Aadhaar {international}", "Aadhaar [REDACTED]")

    def test_typical_non_identifiers(self) -> None:
        source = "Order REF-2048 on 13/05/2027. SKU AX-0004, OTP 123456, amount ₹4,50,000.00."
        self.assert_redacts(source, source)

    def test_local_policy_can_add_supported_handles(self) -> None:
        custom = Policy(version="test.2", upi_handles=DEFAULT_POLICY.upi_handles | {"testhandle"})
        result = redact_text("fixture@testhandle", custom)
        self.assertEqual(result.text, "[UPI_ID]")
        self.assertEqual(result.policy_version, "test.2")
        self.assertEqual(redact_text("fixture@testhandle").text, "fixture@testhandle")

    def test_rejects_malformed_and_exhausted_inputs(self) -> None:
        inputs = (
            ("\ud800", "INVALID_TEXT"),
            ("é" * 32769, "INPUT_TOO_LARGE"),
            ("upi://pay?pa= fixture@newhandle", "UNSUPPORTED_CONTENT"),
            ("upi://pay?pa=fixture @ newhandle", "UNSUPPORTED_CONTENT"),
        )
        for source, code in inputs:
            with self.subTest(code=code), self.assertRaisesRegex(ShieldError, rf"^{code}$"):
                redact_text(source)
        with self.assertRaisesRegex(ShieldError, "^CANDIDATE_LIMIT$"):
            redact_text("fixture@upi; fixture@upi", Policy(max_candidates=1))
        with patch("dpdp_shield.filter.monotonic", side_effect=[0.0, 1.0]):
            with self.assertRaisesRegex(ShieldError, "^SCAN_TIMEOUT$"):
                redact_text("safe")
