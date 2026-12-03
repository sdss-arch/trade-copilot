# Contributing

Thanks for your interest in `trade-copilot`. This project is an engineering kernel for
B2B foreign-trade AI SDR and RFQ triage, so correctness, auditability and safety matter
more than raw agent autonomy.

## Development setup

Requirements: Python 3.12+.

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -e ".[api,docs,dev]"
cp .env.example .env   # optional; never commit .env
```

## Before opening a pull request

```bash
python -m unittest discover -s tests -v
python scripts/check_licenses.py --extras api,docs
python -m compileall -q app tests
```

All three commands must pass. CI runs the same checks on Python 3.12.

## Coding guidelines

- Keep the deterministic core deterministic: assertions, workflow transitions, ledger
  writes and policy checks must not depend on an LLM call.
- Prefer small, typed functions and Pydantic models over untyped dictionaries at module
  boundaries.
- Add or update tests for every behaviour change. Tests must run offline and must not
  require real API keys or network access.
- Use `noop` providers by default; external providers (LLM, ESP, email verifier) are
  optional and must degrade gracefully when unconfigured.
- Do not log API keys, raw email addresses, customer documents or private domains.

## Commit messages

Use short imperative subjects, for example:

```text
Add circuit breaker to domain health manager
Fix HMAC verification for empty payloads
```

## Pull requests

- Describe the problem, the approach and any trade-offs.
- Link related issues.
- Keep unrelated refactors out of the same PR.
- Update `README.md`, `.env.example` or `docs/` when configuration or behaviour changes.

## License

By contributing you agree that your contributions are licensed under the
[Apache License 2.0](LICENSE).
