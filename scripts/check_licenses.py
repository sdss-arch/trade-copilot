"""Audit Python dependencies to ensure zero GPL/AGPL copyleft contamination."""

import argparse
from collections import deque
from importlib import metadata
import json
from pathlib import Path
import re
import subprocess
import sys
import tomllib

DISALLOWED_MARKERS = ("gpl", "agpl", "gnu general public", "gnu affero")
ALLOWED_EXCEPTIONS = ("lgpl",)  # LGPL dynamic linking exception
PKG_NAME_RE = re.compile(r"^([A-Za-z0-9_.\-]+)")


def _is_disallowed(license_text: str) -> bool:
    lowered = license_text.lower()
    return any(m in lowered for m in DISALLOWED_MARKERS) and not any(
        ex in lowered for ex in ALLOWED_EXCEPTIONS
    )


def _norm_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _dist_license(dist: metadata.Distribution) -> str:
    lic = dist.metadata.get("License-Expression") or dist.metadata.get("License") or ""
    if not lic:
        classifiers = [
            c for c in dist.metadata.get_all("Classifier", []) if c.startswith("License ::")
        ]
        lic = "; ".join(classifiers) if classifiers else "UNKNOWN"
    return lic.splitlines()[0][:120]


def _project_root_deps(extras: list[str] | None = None) -> list[str]:
    pyproject = Path(__file__).resolve().parent.parent / "pyproject.toml"
    data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    proj = data.get("project", {})
    deps = list(proj.get("dependencies", []))
    opt = proj.get("optional-dependencies", {})
    for ex in extras or []:
        deps.extend(opt.get(ex, []))
    out: list[str] = []
    for dep in deps:
        m = PKG_NAME_RE.match(dep.strip())
        if m:
            out.append(_norm_name(m.group(1)))
    return out


def _audit_project_closure(extras: list[str] | None = None) -> list[tuple[str, str, str]]:
    by_name = {_norm_name(d.metadata.get("Name") or ""): d for d in metadata.distributions()}
    queue = deque(_project_root_deps(extras=extras))
    visited: set[str] = set()
    results: list[tuple[str, str, str]] = []

    while queue:
        pkg = queue.popleft()
        if pkg in visited or pkg not in by_name:
            continue
        visited.add(pkg)
        dist = by_name[pkg]
        results.append((dist.metadata.get("Name") or pkg, dist.version or "0.0.0", _dist_license(dist)))
        for req in dist.requires or []:
            if "; extra ==" in req:
                continue
            m = PKG_NAME_RE.match(req.strip())
            if m:
                queue.append(_norm_name(m.group(1)))
    return results


def _audit_all_installed() -> tuple[str, list[tuple[str, str, str]]]:
    proc = subprocess.run(
        [sys.executable, "-m", "piplicenses", "--format=json"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode == 0:
        packages = json.loads(proc.stdout)
        return (
            "pip-licenses",
            [(p["Name"], p["Version"], str(p.get("License", ""))) for p in packages],
        )
    return (
        "importlib.metadata (all)",
        [
            (d.metadata.get("Name") or "unknown", d.version or "0.0.0", _dist_license(d))
            for d in metadata.distributions()
        ],
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Commercial license compliance auditor")
    parser.add_argument(
        "--all",
        action="store_true",
        help="Audit every package in the current Python environment instead of project closure only.",
    )
    parser.add_argument(
        "--extras",
        default="",
        help="Comma-separated optional-dependency groups to include (e.g. api,docs).",
    )
    args = parser.parse_args()

    if args.all:
        mode, packages = _audit_all_installed()
    else:
        extras = [e.strip() for e in args.extras.split(",") if e.strip()]
        mode = f"project dependency closure (extras={','.join(extras) or 'none'})"
        packages = _audit_project_closure(extras=extras)

    flagged = [(n, v, lic) for n, v, lic in packages if _is_disallowed(lic)]
    print(f"Audited {len(packages)} packages via {mode}.")
    for name, version, lic in sorted(packages):
        print(f"  - {name} ({version}): {lic}")
    if flagged:
        print("FLAGGED COPYLEFT LICENSES FOUND:", file=sys.stderr)
        for name, version, lic in sorted(flagged):
            print(f"  - {name} ({version}): {lic}", file=sys.stderr)
        return 1

    print("OK: No GPL/AGPL packages detected.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
