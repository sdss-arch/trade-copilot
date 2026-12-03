"""Kernel 4: Deterministic Assertion & Compliance Gate Kernel (Zero-Bypass Verification)."""

from datetime import datetime, timedelta, timezone
import re
from pydantic import BaseModel, Field

from app.kernel.ontology import OntologyService
from app.services.b2b_email_writer import contains_ai_cliches
from app.services.email_classifier import evaluate_outreach_policy, hash_email, normalize_email

CLAIMED_STANDARD_RE = re.compile(
    r"\b(DIN\s*\d+|ISO\s*\d+(?:-\d+)?|ASTM\s*[A-Z]\d+(?:-\d+)?|IATF\s*16949|RoHS|REACH|CE|UL)\b",
    re.IGNORECASE,
)
URL_RE = re.compile(r"https?://[^\s]+", re.IGNORECASE)


class AssertionViolation(BaseModel):
    rule: str
    severity: str  # "BLOCK" | "ESCALATE_HUMAN"
    message: str


class AssertionReport(BaseModel):
    passed: bool
    violations: list[AssertionViolation] = Field(default_factory=list)

    @property
    def requires_human(self) -> bool:
        return any(v.severity == "ESCALATE_HUMAN" for v in self.violations)


class AssertionContext(BaseModel):
    factory_entity_id: str | None = None
    account_entity_id: str | None = None
    target_email: str | None = None
    email_category: str = "corporate_biz"
    smtp_status: str = "UNVERIFIED"
    email_source: str = "scraped_public"  # scraped_public | pattern_inferred
    jurisdiction: str = "UNKNOWN"
    jurisdiction_conf: float = 0.0
    mail_gateway: str = "unknown"
    sending_pool_tier: str = "new_warmup"  # new_warmup | mature_aged
    subject: str = ""
    body: str = ""
    tenant_scope: str = "GLOBAL"
    company_cooldown_days: int = 7
    require_compliance_footer: bool = False


class AssertionKernel:
    """Deterministic compile-time style safety gate executed before any external dispatch."""

    def __init__(self, ontology: OntologyService) -> None:
        self.ontology = ontology

    def evaluate_outbound(self, ctx: AssertionContext) -> AssertionReport:
        violations: list[AssertionViolation] = []
        full_text = f"{ctx.subject}\n{ctx.body}"

        # 1. Factory Hard-Fact Grounding (prevent hallucinated standards/certifications)
        if ctx.factory_entity_id:
            hard_facts = self.ontology.get_facts(ctx.factory_entity_id, memory_kind="HARD_FACT")
            allowed_tokens = {
                re.sub(r"\s+", " ", f.fact_value.strip().upper())
                for f in hard_facts
                if f.fact_key.startswith(("standard:", "cert:"))
            }
            for claimed in CLAIMED_STANDARD_RE.findall(full_text):
                norm_claim = re.sub(r"\s+", " ", claimed.strip().upper())
                if norm_claim not in allowed_tokens:
                    violations.append(
                        AssertionViolation(
                            rule="FactoryFactAssertion",
                            severity="BLOCK",
                            message=f"Claimed standard/cert '{norm_claim}' not found in factory HARD_FACT whitelist",
                        )
                    )

        # 2. Anti-AI-Cliche & Length Discipline (exclude legal footer from word count)
        main_body = ctx.body.split("\n\n---\n", 1)[0]
        cliches = contains_ai_cliches(f"{ctx.subject}\n{main_body}")
        if cliches:
            violations.append(
                AssertionViolation(
                    rule="AntiClicheAssertion",
                    severity="BLOCK",
                    message=f"Banned AI clichés detected: {', '.join(cliches)}",
                )
            )
        if len(main_body.split()) > 140:
            violations.append(
                AssertionViolation(
                    rule="AntiClicheAssertion",
                    severity="BLOCK",
                    message="Cold outreach exceeds 140-word industrial readability cap",
                )
            )
        if ctx.require_compliance_footer:
            lowered_body = ctx.body.lower()
            has_unsub = "unsubscribe" in lowered_body or "unsubscribe_url" in lowered_body
            has_sender = "sender:" in lowered_body
            if not (has_unsub and has_sender):
                violations.append(
                    AssertionViolation(
                        rule="ComplianceFooterAssertion",
                        severity="BLOCK",
                        message="Missing mandatory legal sender/unsubscribe footer",
                    )
                )
            if ctx.jurisdiction == "EU_UK_GDPR" and "gdpr art. 14" not in lowered_body:
                violations.append(
                    AssertionViolation(
                        rule="ComplianceFooterAssertion",
                        severity="BLOCK",
                        message="EU/UK GDPR outreach requires Art. 14 source & privacy notice",
                    )
                )

        # 3. Suppression Hash, Jurisdiction Gate & 7-Day Company-Level Contact Rate Lock
        if not ctx.target_email:
            violations.append(
                AssertionViolation(
                    rule="ComplianceAssertion",
                    severity="ESCALATE_HUMAN",
                    message="No target KP email present; route to manual form/WhatsApp review",
                )
            )
        else:
            norm_email = normalize_email(ctx.target_email)
            if self.ontology.is_suppressed(hash_email(norm_email), scope=ctx.tenant_scope):
                violations.append(
                    AssertionViolation(
                        rule="SuppressionAssertion",
                        severity="BLOCK",
                        message="Target email matches irreversible suppression hash",
                    )
                )
            allowed, reason = evaluate_outreach_policy(
                ctx.email_category, ctx.jurisdiction, ctx.jurisdiction_conf, ctx.smtp_status
            )
            if not allowed:
                violations.append(
                    AssertionViolation(
                        rule="JurisdictionPolicyAssertion",
                        severity="ESCALATE_HUMAN",
                        message=reason,
                    )
                )

        if ctx.account_entity_id:
            episodic = self.ontology.get_facts(ctx.account_entity_id, memory_kind="EPISODIC")
            cutoff = datetime.now(timezone.utc) - timedelta(days=ctx.company_cooldown_days)
            for fact in episodic:
                if fact.fact_key == "last_outreach_sent_at":
                    try:
                        sent_dt = datetime.fromisoformat(fact.fact_value)
                        if sent_dt.tzinfo is None:
                            sent_dt = sent_dt.replace(tzinfo=timezone.utc)
                        if sent_dt > cutoff:
                            violations.append(
                                AssertionViolation(
                                    rule="CompanyRateLockAssertion",
                                    severity="BLOCK",
                                    message=(
                                        f"Company-level cooldown active (last contact {fact.fact_value}); "
                                        "preventing domain-wide IT block"
                                    ),
                                )
                            )
                    except ValueError:
                        pass

        # 4. Mail Gateway & Sending Pool Isolation
        if ctx.mail_gateway in {"proofpoint", "mimecast"} and len(URL_RE.findall(ctx.body)) > 1:
            violations.append(
                AssertionViolation(
                    rule="GatewayAssertion",
                    severity="BLOCK",
                    message=f"Strict gateway ({ctx.mail_gateway}) allows at most 1 URL in cold email",
                )
            )
        if (
            ctx.email_source == "pattern_inferred"
            and ctx.smtp_status == "CATCH_ALL"
            and ctx.sending_pool_tier != "mature_aged"
        ):
            violations.append(
                AssertionViolation(
                    rule="PoolIsolationAssertion",
                    severity="BLOCK",
                    message="Pattern-inferred Catch-all emails cannot enter new_warmup domain pool",
                )
            )

        return AssertionReport(passed=not violations, violations=violations)
