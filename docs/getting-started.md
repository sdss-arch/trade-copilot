# Getting started

[Documentation](README.md) / Getting started

## Install

Requirements: Python 3.12+ and Git. Run commands from the repository root.

```bash
git clone https://github.com/sdss-arch/trade-copilot.git
cd trade-copilot
python -m venv .venv
```

Activate the environment on macOS/Linux:

```bash
source .venv/bin/activate
```

On Windows PowerShell:

```powershell
.venv\Scripts\Activate.ps1
```

Install the API and document-processing dependencies:

```bash
python -m pip install -e ".[api,docs]"
```

The default runtime uses SQLite and no-op model, email-verification and ESP adapters.
The text RFQ example below runs locally without provider credentials. Website research
and DNS probing can still use the network.

## Run an RFQ workflow

```bash
python -m app.cli rfq-start --text "Quote 5000 SUS304 bolts, DIN 933"
```

The JSON response includes a generated `run_id`, the parsed `rfq_breakdown` and:

```json
{
  "status": "WAITING_HUMAN",
  "required_action": "CONFIRM_QUOTATION_TERMS"
}
```

Inspect the run and its checkpoints, replacing `RUN_ID` with that identifier:

```bash
python -m app.cli run-status RUN_ID
```

In Bash, resume with commercial terms:

```bash
python -m app.cli signal RUN_ID CONFIRM_QUOTATION_TERMS --payload '{"unit_price_usd":0.55,"confirmed_lead_time_days":25}'
```

The run finishes with `status: COMPLETED` and `state.final_quotation_reply`.
This produces a reply draft; it does not send an RFQ email. To avoid shell-specific
JSON quoting on Windows, submit the equivalent request through the API's `/docs`
page; see [HTTP API](api.md#rfq-example).

For file input:

```bash
python -m app.cli rfq-start --file rfq.pdf --factory-json examples/sample_factory_kb.json
```

Use your own file path. Visual extraction requires the configured VLM; without it,
review the fallback output against the original drawing.

## Start the API

```bash
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

- [Health endpoint](http://127.0.0.1:8000/health)
- [Interactive OpenAPI documentation](http://127.0.0.1:8000/docs)

Configure authentication before allowing access beyond your local development environment.
See [configuration](configuration.md) for settings and provider behavior.

## Other CLI commands

| Task | Command |
| :--- | :--- |
| Analyze sample shipments | `python -m app.cli ingest-shipments examples/sample_shipments.csv` |
| Start account acquisition | `python -m app.cli run-account acme-industrial.example --factory-json examples/sample_factory_kb.json` |
| Register a sending domain | `python -m app.cli domain-add send1.example.com --pool new_warmup --daily-limit 30` |
| Inspect sending domains | `python -m app.cli domain-list` |
| Sweep due timers once | `python -m app.cli tick-timers` |
| Inspect signal outcomes | `python -m app.cli eval-signals` |
| Run the offline agent evaluation | `python -m app.cli agent-eval --prompt-version sdr_v1_engineer` |

Example domains are placeholders. The account workflow may pause for a manually supplied
contact; do not expect sample domains to yield real contacts or deliveries.
Timer sweeps must be invoked explicitly; starting the API does not start a scheduler loop.

## Verify the installation

Install the development extras, then run the repository checks:

```bash
python -m pip install -e ".[api,docs,dev]"
python -m unittest discover -s tests -v
python scripts/check_licenses.py --extras api,docs
python -m compileall -q app tests
```

See [CONTRIBUTING.md](../CONTRIBUTING.md) for change and review guidelines.
