"""Dynamic jurisdiction-aware compliance footer renderer (CAN-SPAM, GDPR Art. 14, CASL)."""


def render_compliance_footer(
    *,
    jurisdiction: str,
    factory_name: str,
    physical_address: str,
    source_url: str | None = None,
    privacy_policy_url: str = "https://example-factory.com/privacy",
    unsubscribe_placeholder: str = "{{unsubscribe_url}}",
) -> str:
    """Render mandatory legal footer matching recipient jurisdiction."""
    addr_line = f"Sender: {factory_name} | {physical_address}"
    unsub_line = f"To stop receiving sourcing emails, reply 'Unsubscribe' or use: {unsubscribe_placeholder}"

    if jurisdiction == "EU_UK_GDPR":
        src = source_url or "your public corporate website"
        return (
            f"\n\n---\n{addr_line}\n"
            f"GDPR Art. 14 Notice: We found your corporate contact on {src} and reached out under "
            f"B2B legitimate interest (Art. 6(1)(f)). Privacy & erasure policy: {privacy_policy_url}\n"
            f"{unsub_line}"
        )

    if jurisdiction == "CA_CASL":
        return (
            f"\n\n---\n{addr_line}\n"
            f"CASL Notice: Commercial electronic message sent on behalf of {factory_name}. "
            f"Consent/business-relationship verification required prior to dispatch.\n"
            f"{unsub_line}"
        )

    # US_CANSPAM / ROW / UNKNOWN default
    return (
        f"\n\n---\n{addr_line}\n"
        f"{unsub_line}"
    )
