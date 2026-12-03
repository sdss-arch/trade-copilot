"""DNS MX/mail-gateway fingerprinting and domain email pattern inference/permutation."""

import asyncio
import re

MX_LINE_RE = re.compile(r"mail exchanger\s*=\s*([^\s,]+)", re.IGNORECASE)

PATTERN_TEMPLATES = (
    "{f}.{last}",
    "{first}.{last}",
    "{f}{last}",
    "{first}_{last}",
    "{first}",
    "{first}{l}",
)


def classify_mail_gateway(mx_hosts: list[str]) -> str:
    """Identify enterprise email gateway from MX hostnames for deliverability pool routing."""
    if not mx_hosts:
        return "none"
    joined = " ".join(mx_hosts).lower()
    if "pphosted.com" in joined or "proofpoint" in joined:
        return "proofpoint"
    if "mimecast.com" in joined:
        return "mimecast"
    if "protection.outlook.com" in joined or "outlook.com" in joined:
        return "microsoft_365"
    if "google.com" in joined or "googlemail.com" in joined or "aspmx.l." in joined:
        return "google_workspace"
    if "barracudanetworks" in joined:
        return "barracuda"
    return "custom"


class DnsMxProbe:
    """Zero-dependency async MX lookup using system nslookup (injectable for tests)."""

    async def lookup_mx(self, domain: str) -> list[str]:
        clean = domain.strip().lower().lstrip("@")
        if not clean or "." not in clean:
            return []
        try:
            proc = await asyncio.create_subprocess_exec(
                "nslookup",
                "-type=mx",
                clean,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=5.0)
        except Exception:  # noqa: BLE001
            return []
        text = stdout.decode("utf-8", errors="replace")
        hosts = [h.rstrip(".").lower() for h in MX_LINE_RE.findall(text)]
        return sorted(set(hosts))


class DomainEmailPermutator:
    """Infer corporate email naming conventions from sample emails and permute KP addresses."""

    @staticmethod
    def infer_pattern_from_samples(emails: list[str]) -> str | None:
        """Infer naming convention from observed corporate emails (e.g., m.davis@ -> {f}.{last})."""
        for email in emails:
            local, _, _ = email.strip().lower().partition("@")
            if "." in local:
                left, right = local.split(".", 1)
                if len(left) == 1 and len(right) >= 2:
                    return "{f}.{last}"
                if len(left) >= 2 and len(right) >= 2:
                    return "{first}.{last}"
            if "_" in local:
                left, right = local.split("_", 1)
                if len(left) >= 2 and len(right) >= 2:
                    return "{first}_{last}"
        return None

    @staticmethod
    def generate_candidates(
        full_name: str,
        domain: str,
        preferred_pattern: str | None = None,
    ) -> list[str]:
        """Generate ranked candidate corporate emails placing inferred pattern first."""
        tokens = [re.sub(r"[^a-z0-9]", "", part.lower()) for part in full_name.split()]
        tokens = [t for t in tokens if t]
        if len(tokens) < 2:
            return []
        first, last = tokens[0], tokens[-1]
        clean_domain = domain.strip().lower()
        mapping = {
            "first": first,
            "last": last,
            "f": first[0],
            "l": last[0],
        }

        ordered_templates = list(PATTERN_TEMPLATES)
        if preferred_pattern and preferred_pattern in ordered_templates:
            ordered_templates.remove(preferred_pattern)
            ordered_templates.insert(0, preferred_pattern)

        candidates: list[str] = []
        seen: set[str] = set()
        for tpl in ordered_templates:
            email = f"{tpl.format(**mapping)}@{clean_domain}"
            if email not in seen:
                seen.add(email)
                candidates.append(email)
        return candidates
