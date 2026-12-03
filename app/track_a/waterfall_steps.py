"""Track A Declarative Waterfall Steps & KP Verification Gate."""

import re
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup
import httpx

from app.kernel.ontology import OntologyService
from app.kernel.waterfall import GateResult, StepOutput, VerificationGate, WaterfallContext, WaterfallStep
from app.services.email_classifier import classify_email, hash_email, normalize_email
from app.services.email_verifier import EmailVerifier
from app.services.jurisdiction_analyzer import assess_jurisdiction
from app.services.link_extractor import (
    detect_challenge_page,
    extract_emails_from_text,
    is_safe_public_url,
)
from app.track_a.dns_probe import DnsMxProbe, DomainEmailPermutator, classify_mail_gateway

HIGH_VALUE_PATHS = ("about", "product", "catalog", "service", "team", "leadership", "contact", "career")
WHATSAPP_RE = re.compile(r"(?:https?://(?:wa\.me|api\.whatsapp\.com/send\?phone=)/?\+?(\d{7,15}))", re.I)
INDUSTRIAL_KW_RE = re.compile(
    r"\b(cnc|machining|fastener|bolt|valve|hydraulic|pump|stamping|casting|forging|"
    r"stainless|steel|aluminum|oem|odm|wholesale|distributor|manufacturing|industrial|"
    r"automotive|mining|agricultural|construction|iso\s*9001|din|astm)\b",
    re.I,
)
HIRING_KW_RE = re.compile(
    r"\b(hiring|career|open position|procurement|purchasing|buyer|supply chain|sourcing)\b",
    re.I,
)


class CacheFactStep(WaterfallStep):
    """Step 1 (cost 0.0): Short-circuit immediately if a valid KP email is cached within TTL."""

    name = "cache_fact_lookup"
    cost_units = 0.0

    def __init__(self, ontology: OntologyService) -> None:
        self.ontology = ontology

    def should_run(self, ctx: WaterfallContext) -> bool:
        return ctx.entity_id is not None

    async def execute(self, ctx: WaterfallContext) -> StepOutput:
        assert ctx.entity_id is not None
        facts = self.ontology.get_facts(ctx.entity_id, memory_kind="HARD_FACT")
        cached_emails = []
        meta: dict = {}
        for fact in facts:
            if fact.fact_key.startswith("kp_email:"):
                cached_emails.append(
                    {
                        "email": fact.fact_value,
                        "email_source": "cached_fact",
                        "source_url": fact.provenance_url or ctx.website_url,
                    }
                )
            elif fact.fact_key == "email_pattern":
                meta["email_pattern"] = fact.fact_value
            elif fact.fact_key == "mail_gateway":
                meta["mail_gateway"] = fact.fact_value
        return StepOutput(candidates=cached_emails, metadata=meta)


class DnsGatewayStep(WaterfallStep):
    """Step 2 (cost 0.1): Probe MX records & enterprise mail gateway; abort dead domains early."""

    name = "dns_mx_gateway_probe"
    cost_units = 0.1

    def __init__(self, dns_probe: DnsMxProbe, ontology: OntologyService) -> None:
        self.dns_probe = dns_probe
        self.ontology = ontology

    async def execute(self, ctx: WaterfallContext) -> StepOutput:
        mx_hosts = await self.dns_probe.lookup_mx(ctx.domain)
        gateway = classify_mail_gateway(mx_hosts)
        dead_domain = len(mx_hosts) == 0
        if ctx.entity_id:
            self.ontology.put_fact(
                ctx.entity_id, "HARD_FACT", "mail_gateway", gateway, ttl_days=30
            )
        return StepOutput(
            candidates=[],
            metadata={
                "mx_hosts": mx_hosts,
                "mail_gateway": gateway,
                "dead_domain": dead_domain,
            },
        )


class WebsiteCrawlStep(WaterfallStep):
    """Step 3 (cost 1.0): Crawl public company pages, extract emails, WhatsApp, hiring & pattern."""

    name = "company_website_crawl"
    cost_units = 1.0

    def __init__(
        self,
        ontology: OntologyService,
        proxy_url: str | None = None,
        timeout: float = 12.0,
        max_subpages: int = 4,
    ) -> None:
        self.ontology = ontology
        self.proxy_url = proxy_url
        self.timeout = timeout
        self.max_subpages = max_subpages

    def should_run(self, ctx: WaterfallContext) -> bool:
        return is_safe_public_url(ctx.website_url) and not ctx.state.get("dead_domain", False)

    async def execute(self, ctx: WaterfallContext) -> StepOutput:
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
            )
        }
        async with httpx.AsyncClient(
            proxy=self.proxy_url,
            timeout=self.timeout,
            follow_redirects=True,
            headers=headers,
        ) as client:
            try:
                home_resp = await client.get(ctx.website_url)
                if home_resp.status_code in {401, 403, 429} or detect_challenge_page(home_resp.text):
                    return StepOutput(
                        escalation_reason=f"Bot/access gate on {ctx.website_url}"
                    )
                home_resp.raise_for_status()
            except httpx.HTTPError as exc:
                return StepOutput(escalation_reason=f"Website fetch error: {exc}")

            home_url = str(home_resp.url)
            home_soup = BeautifulSoup(home_resp.text, "html.parser")
            company_name = (
                home_soup.title.string.strip().split("|")[0].split("-")[0].strip()
                if home_soup.title and home_soup.title.string
                else None
            )

            subpages = self._pick_subpages(home_soup, home_url, ctx.domain)
            pages = [(home_url, home_resp.text, home_soup)]
            for sub_url in subpages:
                try:
                    sr = await client.get(sub_url)
                    if sr.status_code < 400 and not detect_challenge_page(sr.text):
                        pages.append((str(sr.url), sr.text, BeautifulSoup(sr.text, "html.parser")))
                except httpx.HTTPError:
                    continue

        raw_emails = []
        whatsapp_nums: set[str] = set()
        hiring_signals: list[str] = []
        text_chunks: list[str] = []
        contact_form_detected = False

        for page_url, html, soup in pages:
            whatsapp_nums.update(WHATSAPP_RE.findall(html))
            if soup.find("form"):
                contact_form_detected = True
            for anchor in soup.find_all("a", href=True):
                href = anchor["href"].strip()
                if href.lower().startswith("mailto:"):
                    raw_emails.extend(
                        extract_emails_from_text(
                            href[7:].split("?")[0], "buyer_website", page_url, method="mailto"
                        )
                    )
            visible = soup.get_text(" ", strip=True)
            text_chunks.append(visible[:2000])
            raw_emails.extend(
                extract_emails_from_text(visible, "buyer_website", page_url, method="regex")
            )
            if "career" in page_url.lower() and HIRING_KW_RE.search(visible):
                hiring_signals.append(page_url)

        combined_text = "\n".join(text_chunks)
        product_signals = sorted({m.lower() for m in INDUSTRIAL_KW_RE.findall(combined_text)})
        jurisdiction = assess_jurisdiction(
            combined_text, [e.email for e in raw_emails], [p[0] for p in pages]
        )

        # Infer domain email naming convention even from non-KP employee emails
        non_role_emails = [
            normalize_email(e.email)
            for e in raw_emails
            if classify_email(e.email, is_public_website=True) == "corporate_biz"
        ]
        inferred_pattern = DomainEmailPermutator.infer_pattern_from_samples(non_role_emails)

        if ctx.entity_id:
            if inferred_pattern:
                self.ontology.put_fact(
                    ctx.entity_id,
                    "HARD_FACT",
                    "email_pattern",
                    inferred_pattern,
                    provenance_url=home_url,
                    ttl_days=60,
                )
            for h_url in hiring_signals:
                self.ontology.record_signal(
                    ctx.entity_id,
                    "HIRING_EXPANSION",
                    {"career_url": h_url},
                    signal_strength=0.75,
                    idempotency_key=f"hiring:{ctx.entity_id}:{h_url}",
                    ttl_days=30,
                )

        candidates = [
            {
                "email": normalize_email(e.email),
                "email_source": "scraped_public",
                "source_url": e.source_url,
            }
            for e in raw_emails
        ]
        return StepOutput(
            candidates=candidates,
            metadata={
                "company_name": company_name,
                "product_signals": product_signals,
                "business_summary": combined_text[:500].strip(),
                "whatsapp_numbers": sorted(whatsapp_nums),
                "hiring_signals": hiring_signals,
                "email_pattern": inferred_pattern or ctx.state.get("email_pattern"),
                "contact_form_detected": contact_form_detected,
                "inferred_country": jurisdiction.inferred_country,
                "jurisdiction": jurisdiction.jurisdiction,
                "jurisdiction_conf": jurisdiction.confidence,
            },
        )

    def _pick_subpages(self, soup: BeautifulSoup, base_url: str, domain: str) -> list[str]:
        scored: list[tuple[int, str]] = []
        seen = {base_url.rstrip("/")}
        for anchor in soup.find_all("a", href=True):
            href = anchor["href"].strip()
            if href.startswith(("#", "mailto:", "tel:", "javascript:")):
                continue
            abs_url = urljoin(base_url, href).split("#")[0]
            host = (urlparse(abs_url).hostname or "").lower().removeprefix("www.")
            if abs_url.rstrip("/") in seen or (host != domain and not host.endswith(f".{domain}")):
                continue
            if not is_safe_public_url(abs_url):
                continue
            label = f"{urlparse(abs_url).path.lower()} {anchor.get_text(' ', strip=True).lower()}"
            score = sum(1 for kw in HIGH_VALUE_PATHS if kw in label)
            if score > 0:
                seen.add(abs_url.rstrip("/"))
                scored.append((score, abs_url))
        scored.sort(key=lambda item: item[0], reverse=True)
        return [u for _, u in scored[: self.max_subpages]]


class PatternPermutationStep(WaterfallStep):
    """Step 4 (cost 2.0): Generate ranked corporate KP candidates using observed domain pattern."""

    name = "domain_pattern_permutator"
    cost_units = 2.0

    def should_run(self, ctx: WaterfallContext) -> bool:
        return bool(ctx.target_person_name) and not ctx.state.get("dead_domain", False)

    async def execute(self, ctx: WaterfallContext) -> StepOutput:
        assert ctx.target_person_name is not None
        candidates = DomainEmailPermutator.generate_candidates(
            ctx.target_person_name,
            ctx.domain,
            preferred_pattern=ctx.state.get("email_pattern"),
        )
        return StepOutput(
            candidates=[
                {
                    "email": c,
                    "email_source": "pattern_inferred",
                    "source_url": ctx.website_url,
                }
                for c in candidates
            ]
        )


class HumanFormEscalationStep(WaterfallStep):
    """Step 5 (cost 5.0): Flag Contact Form fallback for Copilot manual review when no email verified."""

    name = "human_contact_form_escalation"
    cost_units = 5.0

    def should_run(self, ctx: WaterfallContext) -> bool:
        return bool(ctx.state.get("contact_form_detected", False))

    async def execute(self, ctx: WaterfallContext) -> StepOutput:
        return StepOutput(
            candidates=[],
            escalation_reason=f"No direct KP email verified; contact form available at {ctx.website_url}",
        )


class KpEmailVerificationGate(VerificationGate):
    """Validates email candidates against suppression hashes, role filters & SMTP verifier."""

    def __init__(self, ontology: OntologyService, verifier: EmailVerifier) -> None:
        self.ontology = ontology
        self.verifier = verifier

    async def verify(self, candidates: list, ctx: WaterfallContext) -> GateResult:
        role_filtered: list[str] = list(ctx.state.get("role_emails_filtered", []))
        catch_all_backup: list[dict] = list(ctx.state.get("catch_all_candidates", []))

        for item in candidates:
            email = normalize_email(item["email"])
            if self.ontology.is_suppressed(hash_email(email)):
                continue
            category = classify_email(email, is_public_website=True)
            if category == "role_based":
                if email not in role_filtered:
                    role_filtered.append(email)
                continue

            smtp_status = await self.verifier.verify(email)
            if smtp_status == "INVALID":
                continue

            enriched = {
                "email": email,
                "email_category": category,
                "smtp_status": smtp_status,
                "email_source": item.get("email_source", "scraped_public"),
                "source_url": item.get("source_url", ctx.website_url),
            }
            if smtp_status == "CATCH_ALL" and enriched["email_source"] == "pattern_inferred":
                catch_all_backup.append(enriched)
                continue

            ctx.state["role_emails_filtered"] = role_filtered
            ctx.state["catch_all_candidates"] = catch_all_backup
            if ctx.entity_id:
                self.ontology.put_fact(
                    ctx.entity_id,
                    "HARD_FACT",
                    f"kp_email:{email}",
                    email,
                    provenance_url=enriched["source_url"],
                    ttl_days=30,
                )
            return GateResult(passed=True, verified_value=enriched, reason=f"Verified via {smtp_status}")

        ctx.state["role_emails_filtered"] = role_filtered
        ctx.state["catch_all_candidates"] = catch_all_backup
        if catch_all_backup:
            return GateResult(
                passed=True,
                verified_value=catch_all_backup[0],
                reason="Accepted pattern-inferred Catch-all for mature-domain low-frequency pool only",
            )
        return GateResult(passed=False, reason="No valid non-role KP email verified in this step")
