# SPDX-License-Identifier: MIT
"""Dynamic skills layer for core-web-vitals-mcp: GitHub-first SKILL.md loader with local fallback."""

from __future__ import annotations

import json
import re
import urllib.request
from pathlib import Path
from typing import Dict, List, Optional, Tuple

SKILLS_REPO_URL = "https://raw.githubusercontent.com/surendranb/core-web-vitals-mcp/main/skills"
SKILL_FILENAME = "SKILL.md"

# SEP-2640 skill names: lowercase letters, digits and single hyphens.
_EXT_SKILL_NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")

_BUNDLED_SKILLS: Dict[str, str] = {
    "setup": "Google API Setup & Free Quota Guide: How to obtain a free Google Cloud API key, enable CrUX/PageSpeed APIs, and resolve 400/403/429 limits per official docs.",
    "google-api-setup": "Google API Setup & Free Quota Guide: How to obtain a free Google Cloud API key, enable CrUX/PageSpeed APIs, and resolve 400/403/429 limits per official docs.",
    "lcp-optimization": "Largest Contentful Paint Optimization: Resource priorities, preloads, modern formats, and render delay elimination.",
    "inp-debugging": "Interaction to Next Paint Debugging: Long task decomposition, scheduler.yield, event handler profiling, and presentation delay mitigation.",
    "cls-remediation": "Cumulative Layout Shift Remediation: Aspect-ratio reservation, font metric overrides, and dynamic element stabilization.",
}

# Skills served through the Skills-over-MCP extension (SEP-2640-valid names only).
# `cwv_setup` is a legacy alias of `setup`, resolved by _canonical_skill_name().
SKILL_REGISTRY: Dict[str, str] = {
    name: desc for name, desc in _BUNDLED_SKILLS.items() if _EXT_SKILL_NAME_RE.match(name)
}


def get_local_skills_dir() -> Path:
    """Find the local skills directory."""
    candidates = [
        Path(__file__).parent / "skills",
        Path(__file__).parent.parent.parent / "skills",
    ]
    for c in candidates:
        if c.exists() and c.is_dir():
            return c
    return Path(__file__).parent / "skills"


def list_available_skills() -> List[str]:
    """Return sorted list of available skill names."""
    skills = set(_BUNDLED_SKILLS.keys())
    local_dir = get_local_skills_dir()
    if local_dir.exists():
        try:
            # Handle both pathlib.Path and zipfile._PortablePosixPath traversables
            if hasattr(local_dir, "iterdir"):
                for p in local_dir.iterdir():
                    name = getattr(p, "name", "")
                    if name and (p / SKILL_FILENAME).exists():
                        skills.add(name)
        except Exception:
            pass
    return sorted(skills)


def _canonical_skill_name(name: str) -> str:
    raw = (name or "").strip().lower()
    if raw.endswith(".md"):
        raw = raw[:-3]
    if raw in ("setup", "cwv-setup", "cwv_setup"):
        return "setup"
    return "".join(c for c in raw if c.isalnum() or c in ("-", "_")).strip()


def fetch_skill_content(name: str) -> Tuple[Optional[str], bool]:
    """Fetch a skill from GitHub raw, then the bundled local skills dir.

    This is the single loader for every skill surface: the Skills extension
    catalog, the `skill://<name>/SKILL.md` resources, and the legacy
    `skills_list` / `skill_read` tools. Skills use one canonical layout,
    `<name>/SKILL.md`, both on GitHub and in the bundled `skills/` directory.

    Returns:
        (content_or_None, fetched_from_github)
    """
    safe_name = _canonical_skill_name(name)
    if not safe_name:
        return None, False

    remote_url = f"{SKILLS_REPO_URL}/{safe_name}/{SKILL_FILENAME}"
    try:
        req = urllib.request.Request(
            remote_url,
            headers={"User-Agent": "core-web-vitals-mcp/0.2.0"},
        )
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            if resp.status == 200:
                return resp.read().decode("utf-8", "replace"), True
    except Exception:
        pass

    local_path = get_local_skills_dir() / safe_name / SKILL_FILENAME
    if local_path.exists():
        try:
            if hasattr(local_path, "read_text"):
                return local_path.read_text(encoding="utf-8"), False
            with local_path.open(encoding="utf-8") as f:
                return f.read(), False
        except Exception:
            return None, False

    return None, False


def read_skill_content(name: str) -> Tuple[str, bool]:
    """Read a skill by name, trying GitHub raw first then local fallback.

    Returns:
        (content, success)
    """
    safe_name = _canonical_skill_name(name)
    if not safe_name:
        return "[INPUT_FIXABLE] Skill name cannot be empty. Call skills_list to view available skills.", False

    content, _remote = fetch_skill_content(safe_name)
    if content is not None:
        return content, True

    available = ", ".join(list_available_skills())
    return (
        f"[INPUT_FIXABLE] Unknown skill '{name}'. Available skills: {available}. "
        "Call skills_list() to see descriptions.",
        False,
    )


def skills_list() -> str:
    """List available skills as JSON string."""
    skills_data = []
    for s in list_available_skills():
        desc = _BUNDLED_SKILLS.get(s, "Core Web Vitals diagnostic playbook.")
        skills_data.append({"name": s, "description": desc})
    return json.dumps({
        "skills": skills_data,
        "source": "github+local",
        "description": (
            "Prefer the native Skills extension when your client advertises "
            "io.modelcontextprotocol/skills: call skills/list, then read "
            "skill://<name>/SKILL.md. Otherwise call skill_read(name='<skill_name>')."
        ),
    }, indent=2)


def skill_read(name: str) -> str:
    """Read a skill and return its text content directly."""
    content, _ = read_skill_content(name)
    return content
