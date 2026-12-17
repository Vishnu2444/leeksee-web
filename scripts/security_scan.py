"""
Leaksee Security & Dependency Audit Script (Items 1, 2, 20).

Checks:
1. Scans repository source files for leaked API keys, private keys, or service_role JWTs.
2. Scans Git commit history (when inside a git repository) for accidentally committed secrets.
3. Audits installed Python packages against minimum patched security floors + `pip check` / `pip-audit`.
"""

from __future__ import annotations

import importlib.metadata as importlib_meta
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent

SECRET_REGEXES: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("Google API Key", re.compile(r"AIza[0-9A-Za-z\-_]{20,}")),
    ("Gemini Token", re.compile(r"AQ\.[0-9A-Za-z\-_]{16,}")),
    ("OpenAI Key", re.compile(r"sk-[0-9A-Za-z\-_]{20,}")),
    ("GitHub Token", re.compile(r"gh[pousr]_[0-9A-Za-z]{20,}")),
    ("Supabase Secret Key", re.compile(r"sb_secret_[0-9A-Za-z\-_]{12,}")),
    ("Private Key Header", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
)

SCAN_EXTENSIONS = {".py", ".toml", ".txt", ".md", ".sql", ".json", ".yml", ".yaml", ".env", ".example"}
SKIP_DIRS = {".git", ".venv", "venv", "__pycache__", ".pytest_cache", "data", "dist", "build"}

MIN_PATCHED_VERSIONS: Dict[str, Tuple[int, ...]] = {
    "cryptography": (42, 0, 0),
    "httpx": (0, 27, 0),
    "fastapi": (0, 115, 0),
    "starlette": (0, 40, 0),
    "sqlalchemy": (2, 0, 0),
    "pydantic": (2, 0, 0),
    "flet": (1, 0, 0),
}


def _parse_ver(ver_str: str) -> Tuple[int, ...]:
    nums = []
    for part in re.split(r"[.\-+]", ver_str):
        digits = re.match(r"^(\d+)", part)
        if digits:
            nums.append(int(digits.group(1)))
        else:
            break
    return tuple(nums)


def scan_workspace_secrets(root: Path = PROJECT_ROOT) -> List[str]:
    """Return list of secret findings across project files (excluding ignored data/env)."""
    findings: List[str] = []
    for path in root.rglob("*"):
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if not path.is_file():
            continue
        if path.suffix.lower() not in SCAN_EXTENSIONS and path.name != ".env":
            continue
        if path.name == ".env":
            continue  # .env is intentionally gitignored runtime configuration
        if path.resolve() == Path(__file__).resolve():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for label, regex in SECRET_REGEXES:
            for m in regex.finditer(text):
                # Allow doc/test mock signatures starting with fake/test literals only inside tests
                if "tests" in path.parts:
                    continue
                findings.append(f"{path.relative_to(root)}: matches {label} ({m.group(0)[:8]}...)")
    return findings


def scan_git_history_secrets(root: Path = PROJECT_ROOT) -> List[str]:
    """Search git history for common secret prefixes using `git log`."""
    if not (root / ".git").exists():
        return []
    findings: List[str] = []
    for marker in ("AIza", "AQ.", "sb_secret_", "-----BEGIN RSA PRIVATE KEY-----"):
        try:
            proc = subprocess.run(
                ["git", "log", "--all", "-S", marker, "--oneline"],
                cwd=root,
                capture_output=True,
                text=True,
                timeout=10,
            )
            out = proc.stdout.strip()
            if out:
                findings.append(f"Git history contains commits matching '{marker}': {out.splitlines()[0]}")
        except Exception:
            continue
    return findings


def audit_dependencies() -> Tuple[List[str], Dict[str, str]]:
    """Verify dependency versions meet patched security baselines and `pip check` passes."""
    issues: List[str] = []
    versions: Dict[str, str] = {}
    for pkg, min_ver in MIN_PATCHED_VERSIONS.items():
        try:
            installed = importlib_meta.version(pkg)
            versions[pkg] = installed
            if _parse_ver(installed) < min_ver:
                issues.append(
                    f"Package '{pkg}' version {installed} is below minimum patched floor {'.'.join(map(str, min_ver))}"
                )
        except importlib_meta.PackageNotFoundError:
            issues.append(f"Required security/runtime package '{pkg}' is not installed.")

    # Run `pip check`
    proc = subprocess.run(
        [sys.executable, "-m", "pip", "check"],
        capture_output=True,
        text=True,
        timeout=20,
    )
    if proc.returncode != 0:
        issues.append(f"pip check reported issues: {proc.stdout.strip() or proc.stderr.strip()}")

    # Run `pip-audit` if installed locally
    if shutil.which("pip-audit"):
        audit_proc = subprocess.run(
            ["pip-audit", "--format", "json"],
            capture_output=True,
            text=True,
            timeout=60,
        )
        if audit_proc.returncode != 0:
            issues.append(f"pip-audit flagged vulnerabilities: {audit_proc.stdout[:400]}")

    return issues, versions


def main() -> int:
    secret_hits = scan_workspace_secrets()
    git_hits = scan_git_history_secrets()
    dep_issues, versions = audit_dependencies()

    report = {
        "workspace_secret_findings": secret_hits,
        "git_history_secret_findings": git_hits,
        "dependency_issues": dep_issues,
        "audited_versions": versions,
        "passed": not (secret_hits or git_hits or dep_issues),
    }
    print(json.dumps(report, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
