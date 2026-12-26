import unittest
from unittest.mock import Mock, patch

from dpdp_shield import Policy, ShieldError, ShieldedModel, TextMessage


class GatewayTests(unittest.TestCase):
    def test_transport_sees_only_sanitized_messages(self) -> None:
        captured = []

        def stub_transport(request):
            captured.append(tuple((item.role, item.content) for item in request.messages))
            return "response"

        gateway = ShieldedModel(stub_transport)
        messages = (
            TextMessage("system", "Summarize the support ticket."),
            TextMessage("assistant", "PAN AAAAA0000A"),
            TextMessage("tool", "Found: fixture@upi"),
            TextMessage("user", ("मेरा आधार ०१२३ ", "४५६७", " ८९०१, phone: +1 (202) ", "555-0100")),
        )
        expected = (
            ("system", "Summarize the support ticket."),
            ("assistant", "PAN [PAN]"),
            ("tool", "Found: [UPI_ID]"),
            ("user", "मेरा आधार [AADHAAR], phone: [PHONE]"),
        )
        self.assertEqual(gateway.send(messages), "response")
        self.assertEqual(gateway.send(messages), "response")
        self.assertEqual(captured, [expected, expected])
        self.assertNotIn("४५६७", repr(messages))

    def test_blocks_whole_request_if_any_message_fails(self) -> None:
        transport = Mock()
        gateway = ShieldedModel(transport, Policy(max_text_bytes=40, max_request_bytes=50))
        inputs = (
            (TextMessage("user", "😀" * 11),),
            (TextMessage("user", ("a" * 25, "b" * 20)),),
            (TextMessage("user", "a" * 30), TextMessage("tool", "b" * 30)),
            (TextMessage("system", "ok"), TextMessage("user", "\ud800")),
            (TextMessage("user", {"image": "unsupported"}),),
            (TextMessage("user", ("text", b"unsupported")),),
            (TextMessage("account@example.test", "ok"),),
        )
        for messages in inputs:
            with self.subTest(), self.assertRaises(ShieldError):
                gateway.send(messages)
        transport.assert_not_called()

    def test_blocks_and_obscures_filter_failure(self) -> None:
        transport = Mock()
        gateway = ShieldedModel(transport)
        with patch("dpdp_shield.filter.matching_view", side_effect=ValueError("sensitive fixture")):
            with self.assertRaisesRegex(ShieldError, "^SANITIZATION_FAILED$") as error:
                gateway.send([TextMessage("user", "Aadhaar XXXX XXXX 1234")])
        self.assertIsNone(error.exception.__context__)
        transport.assert_not_called()

    def test_scan_timeout_never_calls_transport(self) -> None:
        transport = Mock()
        gateway = ShieldedModel(transport)
        with patch("dpdp_shield.filter.monotonic", side_effect=[0.0, 1.0]):
            with self.assertRaisesRegex(ShieldError, "^SCAN_TIMEOUT$"):
                gateway.send([TextMessage("user", "ok")])
        transport.assert_not_called()

    def test_request_wide_timeout_never_calls_transport(self) -> None:
        transport = Mock()
        gateway = ShieldedModel(transport)
        with patch("dpdp_shield.gateway.monotonic", side_effect=[0.0, 0.1, 0.3]):
            with self.assertRaisesRegex(ShieldError, "^SCAN_TIMEOUT$"):
                gateway.send([TextMessage("user", "first"), TextMessage("tool", "second")])
        transport.assert_not_called()

    def test_invalid_policy_never_calls_transport(self) -> None:
        transport = Mock()
        with self.assertRaisesRegex(ShieldError, "^INVALID_POLICY$"):
            ShieldedModel(transport, None)
        with self.assertRaisesRegex(ShieldError, "^INVALID_POLICY$"):
            Policy(max_text_bytes=100_000)
        with self.assertRaisesRegex(ShieldError, "^INVALID_POLICY$"):
            Policy(upi_handles=frozenset())
        transport.assert_not_called()

    def test_transport_errors_expose_only_a_safe_code(self) -> None:
        transport = Mock(side_effect=RuntimeError("provider diagnostics"))
        gateway = ShieldedModel(transport)
        with self.assertRaisesRegex(ShieldError, "^TRANSPORT_FAILED$") as error:
            gateway.send([TextMessage("user", "PAN AAAAA0000A")])
        self.assertIsNone(error.exception.__context__)
        self.assertEqual(transport.call_args.args[0].messages[0].content, "PAN [PAN]")
