"""Safe public webpage email extraction, obfuscated email parsing, SSRF & CAPTCHA guards."""

from dataclasses import dataclass, field
import ipaddress
import json
import re
import socket
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from app.schemas.common import ExtractedEmail

STANDARD_EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}")
OBFUSCATED_EMAIL_RE = re.compile(
    r"([a-zA-Z0-9._%+\-]+)\s*(?:\[at\]|\(at\)|\sat\s)\s*([a-zA-Z0-9.\-]+)\s*(?:\[dot\]|\(dot\)|\sdot\s)\s*([a-zA-Z]{2,})",
    re.IGNORECASE,
)

CHALLENGE_MARKERS = (
    "cf-turnstile",
    "verify you are human",
    "checking your browser before accessing",
    "g-recaptcha",
    "h-captcha",
    "captcha-delivery",
)

CONTACT_KEYWORDS = ("contact", "team", "leadership", "about", "procurement", "inquiries")


class ManualReviewRequiredError(Exception):
    """Raised when an external page is gated by a login wall or anti-bot CAPTCHA challenge."""


@dataclass
class LinkInspectionResult:
    """Structured findings from inspecting a public company webpage."""

    emails: list[ExtractedEmail] = field(default_factory=list)
    follow_up_urls: list[str] = field(default_factory=list)


SSRF_BLOCKED_NETWORKS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
)


def _is_ssrf_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return any(ip_obj in net for net in SSRF_BLOCKED_NETWORKS)


def is_safe_public_url(url: str) -> bool:
    """Prevent SSRF by ensuring URL is http(s) and does not resolve to private/loopback networks."""
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False
    hostname = parsed.hostname.lower()
    if hostname in {"localhost", "localhost.localdomain"} or hostname.endswith(
        (".local", ".internal", ".localhost")
    ):
        return False
    try:
        ip = ipaddress.ip_address(hostname)
        return not (_is_ssrf_ip(ip) or ip.is_multicast or ip.is_reserved)
    except ValueError:
        pass
    try:
        addr_info = socket.getaddrinfo(hostname, None, proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        return "." in hostname
    for item in addr_info:
        ip_str = item[4][0]
        try:
            ip = ipaddress.ip_address(ip_str)
            # Note: 198.18.0.0/15 is used by local TUN-mode proxy DNS; block true SSRF ranges only
            if _is_ssrf_ip(ip) or ip.is_multicast:
                return False
        except ValueError:
            return False
    return True


def extract_emails_from_text(
    text: str,
    source_platform: str,
    source_url: str,
    method: str = "regex",
) -> list[ExtractedEmail]:
    """Extract standard and obfuscated [at]/[dot] emails from plain text."""
    seen: set[str] = set()
    results: list[ExtractedEmail] = []

    for match in STANDARD_EMAIL_RE.findall(text):
        email = match.strip().lower().rstrip(".,;:)")
        if email not in seen:
            seen.add(email)
            results.append(
                ExtractedEmail(
                    email=email,
                    source_platform=source_platform,
                    source_url=source_url,
                    extraction_method=method,  # type: ignore[arg-type]
                )
            )

    for user, domain, tld in OBFUSCATED_EMAIL_RE.findall(text):
        email = f"{user}@{domain}.{tld}".lower()
        if email not in seen:
            seen.add(email)
            results.append(
                ExtractedEmail(
                    email=email,
                    source_platform=source_platform,
                    source_url=source_url,
                    extraction_method=method,  # type: ignore[arg-type]
                )
            )
    return results


def detect_challenge_page(html: str) -> bool:
    """Detect CAPTCHA or anti-bot challenge pages; never attempt bypass."""
    lowered = html.lower()
    return any(marker in lowered for marker in CHALLENGE_MARKERS)


def parse_html_for_contacts(
    html: str,
    page_url: str,
    source_platform: str = "buyer_website",
) -> LinkInspectionResult:
    """Parse HTML (mailto links, Next.js __NEXT_DATA__ SSR payloads, visible text) for emails."""
    if detect_challenge_page(html):
        raise ManualReviewRequiredError(f"Anti-bot/CAPTCHA gate encountered on {page_url}")

    result = LinkInspectionResult()
    seen_emails: set[str] = set()

    def _add_emails(items: list[ExtractedEmail]) -> None:
        for item in items:
            if item.email not in seen_emails:
                seen_emails.add(item.email)
                result.emails.append(item)

    soup = BeautifulSoup(html, "html.parser")

    next_data = soup.find("script", id="__NEXT_DATA__")
    if next_data and next_data.string:
        try:
            payload_str = json.dumps(json.loads(next_data.string))
            _add_emails(
                extract_emails_from_text(payload_str, source_platform, page_url, method="ssr_json")
            )
        except json.JSONDecodeError:
            pass

    for anchor in soup.find_all("a", href=True):
        href = anchor["href"].strip()
        anchor_text = anchor.get_text(" ", strip=True).lower()
        if href.lower().startswith("mailto:"):
            raw = href[7:].split("?")[0]
            _add_emails(
                extract_emails_from_text(raw, source_platform, page_url, method="mailto")
            )
            continue

        abs_url = urljoin(page_url, href)
        if any(kw in anchor_text or kw in abs_url.lower() for kw in CONTACT_KEYWORDS):
            if abs_url != page_url and is_safe_public_url(abs_url):
                result.follow_up_urls.append(abs_url)

    visible_text = soup.get_text(" ", strip=True)
    _add_emails(extract_emails_from_text(visible_text, source_platform, page_url, method="regex"))
    return result
