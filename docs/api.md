# HTTP API

[Documentation](README.md) / HTTP API

Start the service using the [installation guide](getting-started.md#start-the-api).
The running application exposes `/docs` and `/openapi.json` as the authoritative
request and response schema. Routes are implemented in
[`app/api/routes.py`](../app/api/routes.py).

## Authentication

Management routes accept either header when `ADMIN_API_KEY` is configured:

```http
X-API-Key: YOUR_ADMIN_API_KEY
```

```http
Authorization: Bearer YOUR_ADMIN_API_KEY
```

ESP webhooks accept `X-Webhook-Signature` or `X-Signature` when
`ESP_WEBHOOK_SECRET` is configured. Compute the HMAC-SHA256 digest over the exact raw
request body. Both `sha256=HEX_DIGEST` and the raw hex digest are accepted.

Each authentication check is disabled when its corresponding secret is unset.
The health route is public. This API currently has a shared admin key, not per-user
roles or tenant-scoped authorization.

## Endpoint reference

| Method | Path | Purpose | Auth when configured |
| :--- | :--- | :--- | :--- |
| `GET` | `/health` | Process health | Public |
| `POST` | `/api/v1/factories` | Register factory knowledge | Admin |
| `POST` | `/api/v1/trade/shipments` | Ingest shipment signals | Admin |
| `POST` | `/api/v1/workflows/account/start` | Start acquisition | Admin |
| `POST` | `/api/v1/workflows/rfq/start` | Start RFQ triage | Admin |
| `POST` | `/api/v1/workflows/{run_id}/signal` | Signal and resume a run | Admin |
| `POST` | `/api/v1/events/factory` | Trigger reactivation | Admin |
| `GET` | `/api/v1/eval/signals` | Inspect signal outcomes | Admin |
| `POST` | `/api/v1/domains` | Register a sending domain | Admin |
| `GET` | `/api/v1/domains` | List domain health | Admin |
| `POST` | `/api/v1/webhooks/esp/{provider}` | Process an ESP event | HMAC |
| `POST` | `/api/v1/scheduler/tick` | Sweep due timers once | Admin |
| `GET` | `/api/v1/memory/search` | Search stored memory | Admin |
| `POST` | `/api/v1/suppression` | Add suppression and optional erasure | Admin |

`/health` returns a process response; it does not check database or provider readiness.

## RFQ example

Submit the following request using `/docs` or your HTTP client. Replace the key with
your configured value, or omit the header for an unconfigured local instance.

```http
POST /api/v1/workflows/rfq/start HTTP/1.1
Host: 127.0.0.1:8000
Content-Type: application/json
X-API-Key: YOUR_ADMIN_API_KEY

{"raw_text":"Quote 5000 SUS304 bolts, DIN 933"}
```

The response includes a generated `run_id`, `state.rfq_breakdown`,
`status: WAITING_HUMAN` and `required_action: CONFIRM_QUOTATION_TERMS`.
To provide commercial terms, replace `RUN_ID` with the returned identifier:

```http
POST /api/v1/workflows/RUN_ID/signal HTTP/1.1
Host: 127.0.0.1:8000
Content-Type: application/json
X-API-Key: YOUR_ADMIN_API_KEY

{
  "signal_name": "CONFIRM_QUOTATION_TERMS",
  "payload": {
    "unit_price_usd": 0.55,
    "payment_terms": "30% T/T deposit, 70% before shipment",
    "confirmed_lead_time_days": 25
  }
}
```

The completed run contains `state.final_quotation_reply`. The workflow prepares a
reply; it does not send an RFQ email. A `file_path` input refers to a path on the API
server, not a client-side upload.

## Integration boundaries

Account acquisition requires previously registered factory knowledge.
Starting a workflow can execute provider or network steps before returning; the API
does not currently hand every start request to a background queue.
Timer processing requires an explicit scheduler invocation. See
[architecture](architecture.md) for state transitions and
[deployment](deployment.md#current-limits) for operational constraints.
