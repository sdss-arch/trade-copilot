"""Track A Durable Workflows built on top of the Next-Gen Kernel."""

from datetime import datetime, timedelta, timezone

from app.core.config import Settings
from app.kernel.agent import LlmChatDriver, compute_human_edit_ratio, record_prompt_calibration
from app.kernel.assertions import AssertionContext, AssertionKernel
from app.kernel.ontology import OntologyService
from app.kernel.waterfall import WaterfallContext, WaterfallEngine
from app.kernel.workflow import (
    Cancel,
    Complete,
    DurableWorkflowEngine,
    Interrupt,
    Next,
    SleepUntil,
    WorkflowDefinition,
)
from app.schemas.b2b import (
    BuyerCompanyProfile,
    BuyerContactCandidate,
    FactoryKnowledgeBase,
)
from app.services.b2b_email_writer import generate_b2b_outreach_draft
from app.services.document_reader import PdfPageRenderer
from app.services.email_verifier import EmailVerifier
from app.track_a.dns_probe import DnsMxProbe
from app.track_a.esp_adapter import DomainHealthManager, EspClient, NoopEspClient
from app.track_a.nurture_and_eval import ProceduralEvalTracker
from app.track_a.sdr_agent import run_sdr_draft_agent
from app.track_a.vlm_rfq import VlmDrawingExtractor, build_vlm_extractor, parse_rfq_artifact
from app.track_a.waterfall_steps import (
    CacheFactStep,
    DnsGatewayStep,
    HumanFormEscalationStep,
    KpEmailVerificationGate,
    PatternPermutationStep,
    WebsiteCrawlStep,
)


def register_track_a_workflows(
    engine: DurableWorkflowEngine,
    ontology: OntologyService,
    settings: Settings,
    email_verifier: EmailVerifier,
    *,
    dns_probe: DnsMxProbe | None = None,
    domain_health: DomainHealthManager | None = None,
    esp_client: EspClient | None = None,
    vlm_extractor: VlmDrawingExtractor | None = None,
    pdf_renderer: PdfPageRenderer | None = None,
    llm_driver: LlmChatDriver | None = None,
) -> None:
    """Register Track A B2B Acquisition, Re-activation, and RFQ Triage workflows."""
    probe = dns_probe or DnsMxProbe()
    esp = esp_client or NoopEspClient()
    vlm = vlm_extractor or build_vlm_extractor(settings)
    assertions = AssertionKernel(ontology)
    eval_tracker = ProceduralEvalTracker(ontology.store, ontology)

    waterfall = WaterfallEngine(
        steps=[
            CacheFactStep(ontology),
            DnsGatewayStep(probe, ontology),
            WebsiteCrawlStep(
                ontology,
                proxy_url=settings.http_proxy_url,
                timeout=settings.http_timeout_seconds,
            ),
            PatternPermutationStep(),
            HumanFormEscalationStep(),
        ],
        gate=KpEmailVerificationGate(ontology, email_verifier),
    )

    # --- Workflow 1: B2BAccountAcquisitionWorkflow ---

    async def node_enrich_kp(state: dict) -> Next | Interrupt:
        domain = state["company_domain"]
        website_url = state.get("website_url") or f"https://{domain}"
        account = ontology.upsert_entity(
            "account", domain, attributes={"website_url": website_url}
        )
        state["account_entity_id"] = account.id
        state["priority_tier"] = account.priority_tier

        ctx = WaterfallContext(
            entity_id=account.id,
            domain=domain,
            website_url=website_url,
            target_person_name=state.get("target_person_name"),
            target_role_title=state.get("target_role_title"),
        )
        trace = await waterfall.run(ctx)
        state["waterfall_trace"] = trace.model_dump()
        state["buyer_meta"] = {
            "company_name": ctx.state.get("company_name") or account.display_name,
            "product_signals": ctx.state.get("product_signals", []),
            "hiring_signals": ctx.state.get("hiring_signals", []),
            "business_summary": ctx.state.get("business_summary", ""),
            "mail_gateway": ctx.state.get("mail_gateway", "unknown"),
            "inferred_country": ctx.state.get("inferred_country", "UNKNOWN"),
            "jurisdiction": ctx.state.get("jurisdiction", "UNKNOWN"),
            "jurisdiction_conf": ctx.state.get("jurisdiction_conf", 0.0),
            "whatsapp_numbers": ctx.state.get("whatsapp_numbers", []),
            "role_emails_filtered": ctx.state.get("role_emails_filtered", []),
        }

        # Persist buyer country/jurisdiction into entity attributes for future FACTORY_EVENT matching
        ontology.upsert_entity(
            "account",
            domain,
            display_name=state["buyer_meta"]["company_name"],
            attributes={
                "inferred_country": state["buyer_meta"]["inferred_country"],
                "jurisdiction": state["buyer_meta"]["jurisdiction"],
                "jurisdiction_conf": state["buyer_meta"]["jurisdiction_conf"],
            },
        )

        if trace.verified_value:
            state["kp_contact"] = trace.verified_value
            return Next(node="draft_outreach", state=state)

        return Interrupt(
            reason="; ".join(trace.escalation_reasons) or "No verified KP email found",
            required_action="PROVIDE_KP_EMAIL_OR_MANUAL_FORM",
            resume_node="apply_human_kp",
            state=state,
        )

    async def node_apply_human_kp(state: dict) -> Next | Cancel:
        sig = state.get("_last_signal") or {}
        if sig.get("name") == "HUMAN_REJECTED":
            return Cancel(reason="Operator skipped account", state=state)
        payload = sig.get("payload") or {}
        if kp_email := payload.get("kp_email"):
            state["kp_contact"] = {
                "email": kp_email.strip().lower(),
                "email_category": "corporate_biz",
                "smtp_status": payload.get("smtp_status", "VALID"),
                "email_source": "human_supplied",
                "source_url": state.get("website_url", ""),
            }
            return Next(node="draft_outreach", state=state)
        return Cancel(reason="No KP email supplied on resume", state=state)

    async def node_draft_outreach(state: dict) -> Next | Cancel:
        factory_ent = ontology.get_entity(state["factory_entity_id"])
        if not factory_ent:
            return Cancel(reason="Factory entity missing", state=state)
        kb = FactoryKnowledgeBase(**factory_ent.attributes)

        meta = state.get("buyer_meta") or {}
        kp = state.get("kp_contact") or {}
        buyer_profile = BuyerCompanyProfile(
            company_domain=state["company_domain"],
            company_name=meta.get("company_name"),
            website_url=state.get("website_url") or f"https://{state['company_domain']}",
            business_summary=meta.get("business_summary", ""),
            product_signals=meta.get("product_signals", []),
            hiring_signals=meta.get("hiring_signals", []),
            contacts=[
                BuyerContactCandidate(
                    email=kp["email"],
                    email_category=kp.get("email_category", "corporate_biz"),
                    smtp_status=kp.get("smtp_status", "UNVERIFIED"),
                    source_url=kp.get("source_url", ""),
                    outreach_allowed=True,
                    outreach_reason="Pending AssertionKernel",
                )
            ]
            if kp.get("email")
            else [],
            inferred_country=meta.get("inferred_country", "UNKNOWN"),
            jurisdiction=meta.get("jurisdiction", "UNKNOWN"),
            jurisdiction_conf=meta.get("jurisdiction_conf", 0.0),
        )

        draft, agent_trace = await run_sdr_draft_agent(
            ontology=ontology,
            factory_entity_id=state["factory_entity_id"],
            factory_kb=kb,
            account_entity_id=state.get("account_entity_id"),
            buyer_profile=buyer_profile,
            settings=settings,
            prompt_version=state.get("prompt_version", "sdr_v1_engineer"),
            llm_driver=llm_driver,
        )
        if agent_trace:
            state["agent_trace"] = agent_trace.model_dump()

        active_signals = ontology.list_active_signals(state["account_entity_id"])
        signal_types = [s.signal_type for s in active_signals]
        body = draft.body
        if "SINGLE_SUPPLIER_RISK" in signal_types:
            body = body.replace(
                "Open to reviewing",
                "Given how exposed single-source supply chains have become recently, open to reviewing",
            )
        state["active_signals"] = signal_types
        state["draft"] = {
            **draft.model_dump(),
            "body": body,
            "physical_sample_box_recommended": state.get("priority_tier") == "A",
        }
        return Next(node="assert_and_gate", state=state)

    async def node_assert_and_gate(state: dict) -> Interrupt | Cancel:
        kp = state.get("kp_contact") or {}
        meta = state.get("buyer_meta") or {}
        draft = state["draft"]
        requires_mature = (
            kp.get("email_source") == "pattern_inferred" and kp.get("smtp_status") == "CATCH_ALL"
        )
        pool_tier = state.get("sending_pool_tier") or (
            "mature_aged" if requires_mature else "new_warmup"
        )
        state["requires_mature_pool"] = requires_mature

        report = assertions.evaluate_outbound(
            AssertionContext(
                factory_entity_id=state.get("factory_entity_id"),
                account_entity_id=state.get("account_entity_id"),
                target_email=kp.get("email"),
                email_category=kp.get("email_category", "corporate_biz"),
                smtp_status=kp.get("smtp_status", "UNVERIFIED"),
                email_source=kp.get("email_source", "scraped_public"),
                jurisdiction=meta.get("jurisdiction", "UNKNOWN"),
                jurisdiction_conf=meta.get("jurisdiction_conf", 0.0),
                mail_gateway=meta.get("mail_gateway", "unknown"),
                sending_pool_tier=pool_tier,
                subject=draft["subject"],
                body=draft["body"],
                require_compliance_footer=True,
            )
        )
        state["assertion_report"] = report.model_dump()
        if not report.passed and not report.requires_human:
            return Cancel(
                reason="; ".join(v.message for v in report.violations),
                state=state,
            )

        reason = (
            "Jurisdiction/compliance human confirmation required"
            if report.requires_human
            else "Copilot approval required before outbound dispatch"
        )
        return Interrupt(
            reason=reason,
            required_action="APPROVE_OUTREACH",
            resume_node="dispatch_and_schedule",
            state=state,
        )

    async def node_dispatch_and_schedule(state: dict) -> SleepUntil | Interrupt | Cancel:
        sig = state.get("_last_signal") or {}
        prompt_ver = (state.get("agent_trace") or {}).get("prompt_version") or state.get(
            "prompt_version", "deterministic"
        )
        if sig.get("name") == "HUMAN_REJECTED":
            if state.get("factory_entity_id"):
                record_prompt_calibration(
                    ontology, state["factory_entity_id"], prompt_ver, approved=False
                )
            return Cancel(reason="Rejected by operator", state=state)

        now = datetime.now(timezone.utc)
        payload = sig.get("payload") or {}
        original_body = state["draft"]["body"]
        edited_body = payload.get("edited_body")
        if state.get("factory_entity_id"):
            edit_ratio = compute_human_edit_ratio(original_body, edited_body)
            record_prompt_calibration(
                ontology,
                state["factory_entity_id"],
                prompt_ver,
                approved=True,
                edit_ratio=edit_ratio,
            )
        if edited_body:
            state["draft"]["body"] = edited_body

        selected_domain = "local-default.invalid"
        if domain_health and domain_health.list_domains():
            dom = domain_health.select_domain_for_send(
                requires_mature_pool=bool(state.get("requires_mature_pool", False))
            )
            if not dom:
                return Interrupt(
                    reason="No healthy sending domain with remaining daily quota",
                    required_action="PROVISION_OR_RESET_SENDING_DOMAIN",
                    resume_node="dispatch_and_schedule",
                    state=state,
                )
            selected_domain = dom["domain"]
            dispatch_res = await esp.dispatch_lead(
                campaign_id=settings.esp_campaign_id or "default-campaign",
                from_domain=selected_domain,
                to_email=state["kp_contact"]["email"],
                subject=state["draft"]["subject"],
                body=state["draft"]["body"],
            )
            if not dispatch_res.accepted:
                return Interrupt(
                    reason=f"ESP rejected dispatch: {dispatch_res.message}",
                    required_action="CHECK_ESP_DISPATCH",
                    resume_node="dispatch_and_schedule",
                    state=state,
                )
            domain_health.record_send(selected_domain)
            state["esp_dispatch"] = dispatch_res.model_dump()

        ontology.put_fact(
            state["account_entity_id"],
            "EPISODIC",
            "last_outreach_sent_at",
            now.isoformat(),
            ttl_days=30,
        )
        ontology.record_signal(
            state["account_entity_id"],
            "OUTREACH_DISPATCHED",
            {
                "email": state["kp_contact"]["email"],
                "from_domain": selected_domain,
                "subject": state["draft"]["subject"],
            },
            signal_strength=0.6,
        )
        eval_tracker.record_outcome(state["account_entity_id"], "SENT")
        state["dispatched_at"] = now.isoformat()
        state["dispatched_from_domain"] = selected_domain
        followup_days = int(state.get("followup_days", 7))
        return SleepUntil(
            wake_at=now + timedelta(days=followup_days),
            resume_node="followup_check",
            state=state,
        )

    async def node_followup_check(state: dict) -> Complete | Cancel:
        signals = ontology.list_active_signals(state["account_entity_id"])
        if any(s.signal_type in {"EMAIL_REPLIED", "EMAIL_UNSUBSCRIBED"} for s in signals):
            return Cancel(reason="Reply or unsubscribe already received", state=state)
        state["followup_ready"] = True
        return Complete(state=state)

    engine.register(
        WorkflowDefinition(
            name="b2b_account_acquisition",
            entry_node="enrich_kp",
            nodes={
                "enrich_kp": node_enrich_kp,
                "apply_human_kp": node_apply_human_kp,
                "draft_outreach": node_draft_outreach,
                "assert_and_gate": node_assert_and_gate,
                "dispatch_and_schedule": node_dispatch_and_schedule,
                "followup_check": node_followup_check,
            },
        )
    )

    # --- Workflow 2: RfqTriageWorkflow ---

    async def node_parse_rfq(state: dict) -> Interrupt:
        kb = None
        if fid := state.get("factory_entity_id"):
            f_ent = ontology.get_entity(fid)
            if f_ent:
                kb = FactoryKnowledgeBase(**f_ent.attributes)

        breakdown = await parse_rfq_artifact(
            raw_text=state.get("raw_text"),
            file_path=state.get("file_path"),
            factory=kb,
            vlm_extractor=vlm,
            pdf_renderer=pdf_renderer,
        )
        rfq_key_source = state.get("raw_text") or str(state.get("file_path") or "")
        rfq_ent = ontology.upsert_entity(
            "rfq_artifact",
            f"rfq:{hash(rfq_key_source)}",
            display_name=breakdown.product_name,
            attributes=breakdown.model_dump(),
        )
        state["rfq_entity_id"] = rfq_ent.id
        state["rfq_breakdown"] = breakdown.model_dump()
        ontology.record_signal(
            rfq_ent.id,
            "RFQ_RECEIVED",
            {"product_name": breakdown.product_name, "warnings": breakdown.missing_info_warnings},
            signal_strength=0.9,
        )
        return Interrupt(
            reason="Awaiting merchandiser/owner unit price, tooling & payment terms confirmation",
            required_action="CONFIRM_QUOTATION_TERMS",
            resume_node="finalize_quotation",
            state=state,
        )

    async def node_finalize_quotation(state: dict) -> Complete | Cancel:
        sig = state.get("_last_signal") or {}
        if sig.get("name") == "HUMAN_REJECTED":
            return Cancel(reason="RFQ declined by factory", state=state)
        terms = sig.get("payload") or {}
        unit_price = terms.get("unit_price_usd")
        payment_terms = terms.get("payment_terms", "30% T/T deposit, 70% before shipment")
        lead_days = terms.get("confirmed_lead_time_days", 30)

        breakdown = state["rfq_breakdown"]
        quote_line = (
            f"Confirmed unit price: USD {unit_price}/pc ({payment_terms}), "
            f"production lead time: {lead_days} days."
            if unit_price is not None
            else f"Payment terms: {payment_terms}, lead time: {lead_days} days."
        )
        final_reply = (
            f"{breakdown['clarification_reply_en']}\n\n"
            f"Commercial Summary (Human-Verified):\n- {quote_line}"
        )
        state["final_quotation_reply"] = final_reply
        return Complete(state=state)

    engine.register(
        WorkflowDefinition(
            name="rfq_triage",
            entry_node="parse_rfq",
            nodes={
                "parse_rfq": node_parse_rfq,
                "finalize_quotation": node_finalize_quotation,
            },
        )
    )

    # --- Workflow 3: B2BReactivationWorkflow (Long-Cycle FACTORY_EVENT Wakeup) ---

    async def node_reactivation_gate(state: dict) -> Interrupt:
        return Interrupt(
            reason=f"Awaiting approval for FACTORY_EVENT ({state['factory_event']['event_type']}) re-activation",
            required_action="APPROVE_REACTIVATION",
            resume_node="dispatch_and_schedule",
            state=state,
        )

    engine.register(
        WorkflowDefinition(
            name="b2b_reactivation",
            entry_node="reactivation_gate",
            nodes={
                "reactivation_gate": node_reactivation_gate,
                "dispatch_and_schedule": node_dispatch_and_schedule,
                "followup_check": node_followup_check,
            },
        )
    )
