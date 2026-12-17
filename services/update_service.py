"""
Leaksee — In-App OTA Update Checker Service.

Checks GitHub Releases for newer versions of Leaksee (non-blocking at startup
or on-demand from Settings -> App Updates) and supports downloading release
bundles/assets with progress reporting.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import httpx

from config.settings import APP_VERSION, GITHUB_REPO

logger = logging.getLogger(__name__)


def parse_version(version_str: str) -> Tuple[int, ...]:
    """Parse semantic version strings like ``'v1.0.2'`` into comparable integer tuples."""
    cleaned = re.sub(r"^[^0-9]*", "", (version_str or "").strip())
    parts = re.findall(r"\d+", cleaned)
    return tuple(int(p) for p in parts) if parts else (0,)


@dataclass
class UpdateInfo:
    current_version: str
    latest_version: str
    update_available: bool
    release_name: str = ""
    release_notes: str = ""
    html_url: str = ""
    assets: List[Dict[str, Any]] = field(default_factory=list)
    checked_at: str = field(default_factory=lambda: datetime.now().strftime("%d %b %Y, %I:%M %p"))
    error: Optional[str] = None


class UpdateService:
    """Checks GitHub Releases for OTA application updates."""

    def check_for_updates(
        self,
        current_version: str = APP_VERSION,
        repo: str = GITHUB_REPO,
        timeout: float = 6.0,
    ) -> UpdateInfo:
        api_url = f"https://api.github.com/repos/{repo}/releases/latest"
        try:
            resp = httpx.get(
                api_url,
                headers={
                    "Accept": "application/vnd.github+json",
                    "User-Agent": "Leaksee-Web-Updater",
                },
                timeout=timeout,
                follow_redirects=True,
            )
            if resp.status_code == 404:
                return UpdateInfo(
                    current_version=current_version,
                    latest_version=current_version,
                    update_available=False,
                    release_name="Up to date",
                    release_notes="No newer GitHub releases published yet.",
                    html_url=f"https://github.com/{repo}/releases",
                )
            if resp.status_code >= 400:
                return UpdateInfo(
                    current_version=current_version,
                    latest_version=current_version,
                    update_available=False,
                    error=f"GitHub API returned HTTP {resp.status_code}",
                    html_url=f"https://github.com/{repo}/releases",
                )

            data = resp.json()
            tag = (data.get("tag_name") or current_version).strip()
            latest_ver = tag.lstrip("vV")
            is_newer = parse_version(latest_ver) > parse_version(current_version)
            assets = [
                {
                    "name": a.get("name", ""),
                    "size": a.get("size", 0),
                    "download_url": a.get("browser_download_url", ""),
                }
                for a in (data.get("assets") or [])
            ]
            return UpdateInfo(
                current_version=current_version,
                latest_version=latest_ver,
                update_available=is_newer,
                release_name=data.get("name") or f"v{latest_ver}",
                release_notes=(data.get("body") or "").strip(),
                html_url=data.get("html_url") or f"https://github.com/{repo}/releases",
                assets=assets,
            )
        except Exception as exc:
            logger.debug("OTA update check skipped/failed: %s", exc)
            return UpdateInfo(
                current_version=current_version,
                latest_version=current_version,
                update_available=False,
                html_url=f"https://github.com/{repo}/releases",
                error=str(exc),
            )

    def download_release_asset(
        self,
        download_url: str,
        dest_path: Path,
        progress_cb: Optional[Callable[[float], None]] = None,
        timeout: float = 30.0,
    ) -> Path:
        """Stream a release asset to ``dest_path``, invoking ``progress_cb(0..1)``."""
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        with httpx.stream("GET", download_url, follow_redirects=True, timeout=timeout) as resp:
            resp.raise_for_status()
            total = int(resp.headers.get("content-length") or 0)
            downloaded = 0
            with open(dest_path, "wb") as f:
                for chunk in resp.iter_bytes(chunk_size=16384):
                    f.write(chunk)
                    downloaded += len(chunk)
                    if progress_cb and total > 0:
                        progress_cb(min(1.0, downloaded / total))
        if progress_cb:
            progress_cb(1.0)
        return dest_path
