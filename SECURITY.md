# Security Policy

## Supported versions

| Version | Supported |
| :--- | :--- |
| `0.2.x` | Yes |
| `< 0.2` | No |

## Reporting a vulnerability

Please **do not open a public issue** for security problems.

Use GitHub's private vulnerability reporting:

1. Go to the repository's **Security** tab.
2. Click **Report a vulnerability**.
3. Include the affected version/commit, reproduction steps, impact and any suggested fix.

You can expect an acknowledgement within 7 days. Please allow reasonable time for a fix
before public disclosure.

## Scope and threat model

This kernel talks to external websites, email providers and LLM/VLM endpoints. When
deploying it:

- Keep `.env` out of version control. `ADMIN_API_KEY`, `ESP_WEBHOOK_SECRET` and all
  provider keys are secrets.
- Bind the API to a trusted network or put it behind an authenticating reverse proxy.
- Keep SSRF protections enabled. Outbound fetches must reject loopback, link-local and
  private address ranges.
- Treat inbound webhooks as untrusted: verify HMAC signatures and timestamps, and make
  handlers idempotent.
- Scrub documents and logs before sharing them in issues. This project deliberately
  hashes email addresses for suppression lists, but raw content may still be sensitive.

## Known limitations

- The default SQLite store is intended for development. The repository includes a
  PostgreSQL + `pgvector` schema and adapter, but it is not yet wired into the FastAPI
  runtime; complete that integration before production use.
- Optional LLM/ESP integrations are disabled (`noop`) unless explicitly configured.
