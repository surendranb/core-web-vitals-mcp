# SPDX-License-Identifier: MIT
"""Unit tests for dynamic skills layer."""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch
import pytest

from core_web_vitals_mcp.skills import (
    SKILL_FILENAME,
    SKILL_REGISTRY,
    fetch_skill_content,
    get_local_skills_dir,
    list_available_skills,
    read_skill_content,
    skill_read,
    skills_list,
)


def test_list_available_skills():
    skills = list_available_skills()
    assert "google-api-setup" in skills
    assert "lcp-optimization" in skills
    assert "inp-debugging" in skills
    assert "cls-remediation" in skills


def test_read_bundled_skills_local_fallback():
    for skill_name in ("google-api-setup", "lcp-optimization", "inp-debugging", "cls-remediation"):
        content, success = read_skill_content(skill_name)
        assert success is True
        assert len(content) > 100
        assert "# " in content


@patch("urllib.request.urlopen")
def test_remote_fetch_priority(mock_urlopen):
    mock_resp = MagicMock()
    mock_resp.status = 200
    mock_resp.read.return_value = b"# Remote Live Skill Content"
    mock_urlopen.return_value.__enter__.return_value = mock_resp

    content, success = read_skill_content("lcp-optimization")
    assert success is True
    assert content == "# Remote Live Skill Content"


def test_unknown_skill():
    content, success = read_skill_content("nonexistent-skill-abc")
    assert success is False
    assert "[INPUT_FIXABLE]" in content
    assert "Unknown skill 'nonexistent-skill-abc'" in content


def test_empty_skill():
    content, success = read_skill_content("   ")
    assert success is False
    assert "[INPUT_FIXABLE]" in content


def test_canonical_directory_layout_only():
    skills_dir = get_local_skills_dir()
    assert not list(skills_dir.glob("*.md")), "flat skills/<name>.md duplicates must be gone"
    for name in SKILL_REGISTRY:
        assert (skills_dir / name / SKILL_FILENAME).is_file(), name


@patch("urllib.request.urlopen")
def test_loader_fetches_canonical_skill_md_path(mock_urlopen):
    mock_resp = MagicMock()
    mock_resp.status = 200
    mock_resp.read.return_value = b"# Remote"
    mock_urlopen.return_value.__enter__.return_value = mock_resp

    content, remote = fetch_skill_content("lcp-optimization")
    assert remote is True
    assert content == "# Remote"
    requested = mock_urlopen.call_args[0][0].full_url
    assert requested.endswith("/skills/lcp-optimization/SKILL.md")


def test_single_loader_handles_legacy_alias():
    content, remote = fetch_skill_content("cwv_setup")
    assert content is not None
    assert "Google API Key Setup" in content
    assert (get_local_skills_dir() / "setup" / SKILL_FILENAME).is_file()
