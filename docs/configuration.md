# Configuration

[Documentation](README.md) / Configuration

Settings are defined in [`app/core/config.py`](../app/core/config.py).
Process environment variables take precedence over the `.env` file in the working
directory, followed by model defaults. Empty values use the model default.
Settings are cached per process; restart the service after changing them.

Copy [`.env.example`](../.env.example) to `.env` if needed:

```bash
cp .env.example .env
```

In Windows PowerShell:

```powershell
Copy-Item .env.example .env
```

## Storage and HTTP

| Variable | Default | Behavior |
| :--- | :--- | :--- |
| `APP_NAME` | `Foreign Trade AI Kernel (Track A)` | API title |
| `SQLITE_DB_PATH` | `./trade_copilot.db` | Active API and CLI database |
| `DATABASE_URL` | Local PostgreSQL development DSN | Reserved; does not select the API database backend |
| `REDIS_URL` | Unset | Reserved; no Redis service is required by the current runtime |
| `HTTP_PROXY_URL` | Unset | Proxy used by supporting outbound HTTP clients |
| `HTTP_TIMEOUT_SECONDS` | `15.0` | Timeout used by supporting outbound HTTP clients |

The sample `.env` also contains a Redis DSN. Its presence does not enable a Redis worker
or queue. See [deployment limits](deployment.md#current-limits).

## Authentication

| Variable | Default | Behavior |
| :--- | :--- | :--- |
| `ADMIN_API_KEY` | Unset | When set, management routes require `X-API-Key` or a Bearer token |
| `ESP_WEBHOOK_SECRET` | Unset | When set, ESP webhooks require an HMAC-SHA256 signature |

When either secret is unset, its corresponding authentication check allows requests.
The local no-credential experience must not be treated as a secured public deployment.
See the [API reference](api.md) for header formats.

## Providers

| Variable | Default | Behavior |
| :--- | :--- | :--- |
| `EMAIL_VERIFIER_PROVIDER` | `noop` | `noop` or `millionverifier` |
| `EMAIL_VERIFIER_API_KEY` | Unset | MillionVerifier credential |
| `ESP_PROVIDER` | `noop` | `noop`, `instantly` or `smartlead` |
| `ESP_API_KEY` | Unset | ESP credential |
| `ESP_CAMPAIGN_ID` | Unset | Campaign used for dispatch; workflow fallback is `default-campaign` |
| `LLM_API_KEY` | Unset | Enables configured model integrations |
| `LLM_BASE_URL` | `https://api.openai.com/v1` | OpenAI-compatible endpoint |
| `LLM_MODEL` | `gpt-4o-mini` | Configured chat model identifier |
| `VLM_MODEL` | `gpt-4o-mini` | Configured vision model identifier |

The model identifiers above are implementation defaults, not availability guarantees.
Select models supported by your endpoint.

No-op dispatch simulates acceptance; it does not prove external delivery. No-op model
and verification behavior allow local development. Website and DNS steps can still
perform outbound requests. Validate provider configuration and responses before relying
on real outreach.

## Containers

The repository Compose service forwards only `SQLITE_DB_PATH` to the container.
A root `.env` is not automatically injected into the service, and the Docker build
excludes it. Use an explicit Compose override to pass required settings; see
[deployment](deployment.md#configure-container-settings).
