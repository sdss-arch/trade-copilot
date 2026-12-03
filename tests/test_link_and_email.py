"""Unit tests for HTML contact extraction, SSRF protection, email classification, and compliance gates."""

import json
import unittest

from app.services.email_classifier import (
    classify_email,
    evaluate_outreach_policy,
    hash_email,
)
from app.services.jurisdiction_analyzer import assess_jurisdiction
from app.services.link_extractor import (
    ManualReviewRequiredError,
    is_safe_public_url,
    parse_html_for_contacts,
)


class TestLinkAndEmail(unittest.TestCase):
    def test_ssrf_blocks_private_and_localhost_urls(self) -> None:
        self.assertFalse(is_safe_public_url("http://localhost:8000/admin"))
        self.assertFalse(is_safe_public_url("http://127.0.0.1/secret"))
        self.assertFalse(is_safe_public_url("http://192.168.1.10/router"))
        self.assertFalse(is_safe_public_url("http://169.254.169.254/latest/meta-data"))
        self.assertFalse(is_safe_public_url("file:///etc/passwd"))
        self.assertTrue(is_safe_public_url("https://acme-hydraulics.example"))

    def test_parse_ssr_next_data_mailto_and_obfuscated_emails(self) -> None:
        next_payload = {
            "props": {
                "pageProps": {
                    "contacts": [{"role": "Purchasing", "email": "j.miller@acme-ind.example"}]
                }
            }
        }
        html = f"""
        <html>
          <body>
            <script id="__NEXT_DATA__" type="application/json">{json.dumps(next_payload)}</script>
            <a href="mailto:s.lee@acme-ind.example">Sales</a>
            <p>Backup: procurement [at] acme-ind [dot] example</p>
            <a href="/contact">Contact Purchasing</a>
          </body>
        </html>
        """
        res = parse_html_for_contacts(html, "https://acme-ind.example", source_platform="buyer_website")
        emails = [e.email for e in res.emails]
        self.assertIn("j.miller@acme-ind.example", emails)
        self.assertIn("s.lee@acme-ind.example", emails)
        self.assertIn("procurement@acme-ind.example", emails)
        self.assertIn("https://acme-ind.example/contact", res.follow_up_urls)

    def test_captcha_page_raises_manual_review_without_bypass(self) -> None:
        html = "<html><body><div class='cf-turnstile'>Verify you are human</div></body></html>"
        with self.assertRaises(ManualReviewRequiredError):
            parse_html_for_contacts(html, "https://blocked-buyer.com")

    def test_email_classifier_and_outreach_policy(self) -> None:
        self.assertEqual(classify_email("j.miller@acme-ind.example"), "corporate_biz")
        self.assertEqual(
            classify_email("buyer.shop@gmail.com", is_public_website=True), "public_webmail"
        )
        self.assertEqual(classify_email("info@acme-ind.example"), "role_based")
        self.assertEqual(
            classify_email("personal@yahoo.com", is_public_website=False), "private_unsolicited"
        )
        self.assertEqual(
            hash_email(" J.Miller@Acme-Ind.example "), hash_email("j.miller@acme-ind.example")
        )

        ok_us, _ = evaluate_outreach_policy("corporate_biz", "US_CANSPAM", 0.85, "VALID")
        self.assertTrue(ok_us)

        ok_eu, _ = evaluate_outreach_policy("corporate_biz", "EU_UK_GDPR", 0.80, "VALID")
        self.assertTrue(ok_eu)

        ok_ca, _ = evaluate_outreach_policy("corporate_biz", "CA_CASL", 0.90, "VALID")
        self.assertFalse(ok_ca)

        ok_role, _ = evaluate_outreach_policy("role_based", "US_CANSPAM", 0.90, "VALID")
        self.assertFalse(ok_role)

        ok_invalid, _ = evaluate_outreach_policy("corporate_biz", "US_CANSPAM", 0.90, "INVALID")
        self.assertFalse(ok_invalid)

    def test_jurisdiction_assessment(self) -> None:
        us = assess_jurisdiction("Houston, Texas hydraulic supplier | $25k MOQ", [], [])
        self.assertEqual(us.jurisdiction, "US_CANSPAM")
        self.assertGreaterEqual(us.confidence, 0.8)

        uk = assess_jurisdiction("Industrial fasteners", ["j.doe@ukbolts.co.uk"], [])
        self.assertEqual(uk.jurisdiction, "EU_UK_GDPR")
        self.assertEqual(uk.inferred_country, "UK")

        unknown = assess_jurisdiction("Global industrial supply", ["hello@gmail.com"], [])
        self.assertEqual(unknown.jurisdiction, "UNKNOWN")


if __name__ == "__main__":
    unittest.main()
