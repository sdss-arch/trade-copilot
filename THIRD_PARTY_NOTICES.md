# Third-Party Notices

This project uses permissive open-source dependencies only (MIT, Apache-2.0, BSD, PSF, MPL-2.0, HPND).
Run `python scripts/check_licenses.py --extras api,docs` before shipping to ensure no GPL/AGPL transitive dependencies are introduced.

Key upstream open-source libraries used or optionally integrated:
- Pydantic (MIT License)
- HTTPX (BSD-3-Clause License)
- BeautifulSoup4 (MIT License)
- FastAPI (MIT License) - optional `[api]` extra
- Uvicorn (BSD-3-Clause License) - optional `[api]` extra
- asyncpg (Apache-2.0 License) - optional `[api]` extra
- redis-py (MIT License) - optional `[api]` extra
- pypdf (BSD-3-Clause License) - optional `[docs]` extra
- python-docx (MIT License) - optional `[docs]` extra
- pypdfium2 (Apache-2.0 / BSD-3-Clause Dual License) - optional `[docs]` extra
- Pillow (HPND License) - optional `[dev]` extra, used by tests to generate fixture images
