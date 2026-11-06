import unittest
import xml.etree.ElementTree as ET

from sms_gateway import build_list_request, build_send_request, parse_messages, validate_message


class SmsGatewayContractTest(unittest.TestCase):
    def test_send_request_preserves_special_characters(self):
        root = ET.fromstring(build_send_request("+15551234567", "A < B & C", "2026-11-05 12:00:00"))
        self.assertEqual(root.findtext("Phones/Phone"), "+15551234567")
        self.assertEqual(root.findtext("Content"), "A < B & C")
        self.assertEqual(root.findtext("Length"), "9")

    def test_validation_rejects_unsafe_boundaries(self):
        for phone, content in [("+1;reboot", "ok"), ("12", "ok"), ("+15551234567", ""), ("+15551234567", "x" * 1601)]:
            with self.subTest(phone=phone, length=len(content)):
                with self.assertRaises(ValueError):
                    validate_message(phone, content)

    def test_list_contract_and_response_mapping(self):
        request = ET.fromstring(build_list_request(2, 25, 1))
        self.assertEqual(request.findtext("PageIndex"), "2")
        self.assertEqual(request.findtext("ReadCount"), "25")
        response = parse_messages("<response><Count>1</Count><Messages><Message><Index>7</Index><Phone>+15551234567</Phone><Content>hello</Content></Message></Messages></response>")
        self.assertEqual(response, {"count": 1, "messages": [{"Index": "7", "Phone": "+15551234567", "Content": "hello"}]})


if __name__ == "__main__":
    unittest.main()
